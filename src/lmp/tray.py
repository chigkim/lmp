"""lmp: a tray icon on Windows and macOS that starts, stops and watches the background gateway.

    lmp [--host ADDR] [--port N] [--config PATH] [--plans-every MINUTES]

The tray starts the gateway when it opens, or uses the existing gateway if it is already running. Quitting from the tray menu stops the gateway and all its Claude sessions, including active ones.

The icon is green while the gateway answers, red when its process lives but its port does not answer, amber while it starts or stops, and grey when it is stopped. The menu opens the console log and config.toml, and its `Host: URL` line copies the gateway's URL. `Launch at login`, checked while it is on, installs or uninstalls starting the tray at login; see lmp.login.

At startup, a Git installation made with `uv tool install` checks the remote branch and offers an update if its commit differs. Accepting stops the gateway and quits the tray, then lmp.update runs `uv tool upgrade lmp` and relaunches the tray, which starts the gateway and says how the update went.

The tray reads the host and port from config.toml's [proxy] section on startup, as `lmp` does, unless --host or --port is given.

While the gateway runs, the menu offers to close its idle Claude sessions, each a `claude` process; busy ones, mid-reply
or waiting on tools their client runs, are left alone by that menu item. Closing an idle session only costs its next request a fresh start. The Codex side keeps no session process to close. The menu reports command failures.

The menu also lists what the Claude and Codex plans' windows have left: percent left, and when each resets. They are
read when the tray starts, every 15 minutes unless --plans-every says otherwise, and when the `Refreshed Plans 5m ago` line is clicked. The tray checks which providers list models on startup. A provider that lists none gets no plan lines, and without Claude there is no session item. If neither lists any, both are shown, saying why they cannot be read. Codex costs nothing to read; Claude costs nothing while its usage endpoint answers, and a one-word Haiku call when it does not.
"""
import argparse
import contextlib
import io
import os
import shutil
import sys
import threading
import time
from datetime import datetime

from . import daemon, login, plans, update
from .home import HOME
from .systray import confirm_update, copied, on_main, opened, prepared

POLL = 3  # seconds between status checks
TIP = 127  # Windows cuts a tooltip at 127 characters
PLANS = {"anthropic": "Claude", "openai": "Codex"}  # a provider and the plan it spends
PLAN_LINES = 16  # pystray menus are fixed in length, so the plan lines are this many slots, the unused ones hidden
COLORS = {"running": (46, 160, 67), "not answering": (200, 50, 50), "busy": (230, 160, 0), "stopped": (128, 128, 128)}


def window_line(label, window):
    """`Claude 5h, 95%, in 4h40m, at 9:10 PM`: percent left and the reset, its time rounded to the minute, since a
    reset logged at 9:09:59.9 is the one at 9:10."""
    resets = round(window.resets / 60) * 60
    return f"{label}, {window.left}%, in {plans.span(resets - time.time())}, at {plans.when(resets)}"


def image(state):
    from PIL import Image, ImageDraw
    picture = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(picture).ellipse((6, 6, 58, 58), fill=COLORS[state] + (255,), outline=(255, 255, 255, 255), width=4)
    return picture


class Tray:
    def __init__(self, args):
        self.given = args  # --host and --port as given: None for whatever config.toml says
        self.args, self.said = args, getattr(args, "updated", None) or ""  # what the last command printed
        # a failure the menu shows: a command's, a check's, config.toml's, or the update's that started this tray
        self.alert = self.said if getattr(args, "update_failed", False) else ""
        self.reconfigure()
        self.state, self.pid = None, None  # no state yet, so the first check shows one
        self.head = None  # the plans' first line as last drawn
        self.counts = None  # the gateway's Claude sessions, {"open": n, "busy": n}, or why they could not be counted
        self.busy = threading.Lock()
        self.drawing = threading.RLock()  # the watch loops and menu commands can all redraw
        self.stopping = threading.Event()
        self.icon = None
        self.every = args.plans_every * 60
        self.report, self.read_at, self.problem = None, None, ""
        self.reading = threading.Lock()
        self.wake = threading.Event()
        self.shown = set(PLANS.values())  # the plans whose provider lists models; both until that is known
        self.find = True  # ask which providers list models before the next reading
        self.provider_errors = {}

    def reconfigure(self):
        """Take up config.toml's host and port; a config.toml that cannot be read keeps the last and says why."""
        try:
            self.args = daemon.configured(self.given)
            if self.alert.startswith(("cannot read ", "[proxy] ")):
                self.said = self.alert = ""
        except ValueError as problem:
            self.said = self.alert = str(problem)
            if self.args.host is None or self.args.port is None:  # nothing read yet: the defaults
                self.args = argparse.Namespace(**{**vars(self.given), "host": self.given.host or daemon.DEFAULT_HOST,
                                                  "port": self.given.port or daemon.DEFAULT_PORT})

    def read(self):
        """The gateway's state now, from its pid file and its port."""
        if self.busy.locked():
            return "busy", self.pid
        pid = daemon.running(self.args.port)
        if not pid:
            return "stopped", None
        return ("running" if daemon.listening(self.args.host, self.args.port) else "not answering"), pid

    def show(self, force=False):
        with self.drawing:
            state, self.pid = self.read()
            counts = self.count() if state == "running" else None
            head = self.plan_lines()[0]  # "5m ago" ages, and a Windows menu is drawn once until the next redraw
            if (state, counts, head) == (self.state, self.counts, self.head) and not force:
                return
            self.state, self.counts, self.head = state, counts, head
            self.redraw()

    def count(self):
        try:
            return daemon.asked(self.args, "/lmp/sessions")["claude"]
        except (OSError, LookupError, TypeError) as problem:
            return f"could not count sessions: {problem}"

    def idle_sessions(self):
        return self.counts["open"] - self.counts["busy"] if isinstance(self.counts, dict) else 0

    def redraw(self):
        with self.drawing:
            picture, title = image(self.state or "stopped"), self.tooltip()
            on_main(lambda: self.draw(picture, title))

    def tooltip(self):
        if self.state != "running":
            return self.status()
        windows = [f"{label} {window.left}%" for label, window in plans.labelled(self.report)] if self.report else []
        text = ", ".join(windows) or "lmp"
        return text if len(text) <= TIP else text[:TIP - 3] + "..."

    def draw(self, picture, title):
        self.icon.icon, self.icon.title = picture, title
        self.icon.update_menu()

    def url(self):
        return daemon.url(self.args.host, self.args.port)

    def copy_url(self):
        """Put the gateway's URL on the clipboard, and say so or why not."""
        url = self.url()
        try:
            copied(url)
            said = f"copied {url}"
        except Exception as problem:
            said = f"could not copy {url}: {problem}"
        if self.icon.HAS_NOTIFICATION:
            self.icon.notify(said[:255], "lmp")

    def status(self):
        return {"not answering": f"pid {self.pid} is not answering on port {self.args.port}",
                "busy": "working...", "stopped": "stopped"}.get(self.state, "checking...")

    def watch(self, icon):
        on_main(lambda: setattr(icon, "visible", True))
        if self.said and icon.HAS_NOTIFICATION:  # how the update that started this tray went
            icon.notify(self.said[:255], "lmp update")
        self.act("start")
        threading.Thread(target=self.watch_plans, daemon=True).start()
        while not self.stopping.is_set():
            try:
                self.show()
            except Exception as problem:  # a failed check must not end the loop that shows the next one
                self.alert = f"could not check: {problem}"
            self.stopping.wait(POLL)

    def plan_lines(self):
        """The menu's plan lines: how long ago they were read, one a window, then any plan that could not be read."""
        if self.reading.locked():
            head = "Refreshing Plans..."
        elif self.read_at:
            age = (datetime.now() - self.read_at).total_seconds()
            head = "Refreshed Plans " + ("just now" if age < 60 else f"{plans.span(age - age % 60)} ago")
        else:
            head = "Refresh Plans"
        if self.problem:
            head += f"; the last refresh failed: {self.problem}"
        if not self.report:
            return [head]
        return [head] + [window_line(label, window) for label, window in plans.labelled(self.report)]

    def provider_alerts(self):
        alerts = {line.partition(":")[0]: line for line in plans.unread(self.report or [])}
        return {**alerts, **self.provider_errors}

    def read_plans(self):
        """Read every plan now, unless a reading is already going; the last reading is kept if this one fails."""
        if not self.reading.acquire(blocking=False):
            return
        try:
            previous = self.provider_alerts()
            self.redraw()
            if self.find:
                self.find = False
                self.shown = self.available()
            try:
                self.report, self.read_at, self.problem = plans.asked(tuple(self.shown)), datetime.now(), ""
            except Exception as problem:
                self.problem = str(problem)[:100]
        finally:
            self.reading.release()
        self.redraw()
        for name, error in self.provider_alerts().items():
            if error != previous.get(name) and self.icon.HAS_NOTIFICATION:
                self.icon.notify(error[:255], "lmp")

    def available(self):
        """Record provider errors and select plans whose provider lists models, or both if neither does."""
        try:
            found = daemon.listed()
        except Exception as problem:
            found = dict.fromkeys(PLANS, problem)
        shown, errors = set(), {}
        for provider, name in PLANS.items():
            models = found.get(provider)
            if isinstance(models, list) and models:
                shown.add(name)
            else:
                detail = str(models) if isinstance(models, BaseException) else "no models found"
                errors[name] = f"{name}: could not list models: {detail}"
        self.provider_errors = errors
        return shown or set(PLANS.values())

    def watch_plans(self):
        while not self.stopping.is_set():
            self.read_plans()
            self.wake.wait(self.every)
            self.wake.clear()

    def check_update(self):
        # An updater relaunch should report the result, not immediately ask to update again.
        if getattr(self.given, "updated", None) or self.stopping.is_set():
            return
        source = update.git_source()
        if source and update.available(source):
            def prompt():
                if not self.stopping.is_set() and confirm_update() and not self.stopping.is_set():
                    self.update()
            on_main(prompt)

    def act(self, command):
        """Start the gateway, stop it and quit, or close idle sessions, off the menu's thread."""
        def run():
            if not self.busy.acquire(blocking=False):
                return
            try:
                if self.stopping.is_set():
                    return
                self.show()
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    failed = False
                    try:
                        if command == "close-idle":
                            closed = daemon.asked(self.args, "/lmp/sessions/close-idle", "POST")["closed"]
                            print(f"closed {closed} idle Claude session{'s' * (closed != 1)}")
                        elif command == "quit":
                            failed = bool(daemon.stop(self.args))
                        else:  # start
                            failed = bool(daemon.start(self.args))
                    except Exception as problem:
                        print(str(problem) if command == "start" else f"{command} failed: {problem}")
                        failed = True
                self.said = out.getvalue().strip()
                if command == "start" and failed:
                    detail = self.said.splitlines()[-1] if self.said else "unknown error"
                    self.said = f"Could not start gateway: {detail}"
                if failed or command != "start":
                    self.alert = self.said if failed else ""
                if command == "quit" and not failed:
                    self.close()
                    return
            finally:
                self.busy.release()
            self.show(force=True)  # the state may be the same, but what the command said is new
            if self.said and self.icon.HAS_NOTIFICATION and (failed or command != "start"):
                self.icon.notify(self.said[:255], f"lmp {command}")
            if command == "start":
                self.check_update()
        threading.Thread(target=run, daemon=True).start()

    def update(self):
        """Stop the gateway and hand off the upgrade and tray relaunch to lmp.update."""
        def run():
            if not self.busy.acquire(blocking=False):
                return
            if self.stopping.is_set():
                self.busy.release()
                return
            try:
                uv = shutil.which("uv")
                if not uv:
                    raise OSError("uv is not on PATH")
                with contextlib.redirect_stdout(io.StringIO()):
                    if daemon.stop(self.args):
                        raise OSError(f"could not stop the gateway on port {self.args.port}")
                tray = self.command()
                helper = [daemon.python(), "-I", "-m", "lmp.update", "--wait", str(os.getpid()), "--uv", uv]
                update.LOG.parent.mkdir(parents=True, exist_ok=True)
                with open(update.LOG, "w", encoding="utf-8") as out:
                    daemon.spawn(helper + ["--"] + tray, out)
            except Exception as problem:
                self.said = self.alert = f"update failed: {problem}"
                self.busy.release()
                self.show(force=True)
                if self.icon.HAS_NOTIFICATION:
                    self.icon.notify(self.said[:255], "lmp update")
                return
            self.close()  # busy stays held: nothing else runs while the tray goes
        threading.Thread(target=run, daemon=True).start()

    def command(self):
        """The command that starts this tray again, with the options it was given."""
        given = self.given
        tray = [sys.executable, "-I", "-m", "lmp.tray", "--config", given.config,
                "--plans-every", str(given.plans_every)]
        tray += ["--host", given.host] * (given.host is not None)
        tray += ["--port", str(given.port)] * (given.port is not None)
        return tray

    def toggle_login(self):
        """Install or uninstall launching this tray at login. The checkmark shows success, and macOS announces the new
        login item itself, so only a failure is notified."""
        try:
            if login.enabled():
                login.disable()
                said = "lmp will not launch at login"
            else:
                login.enable(self.command())
                said = "lmp will launch at login"
            if self.alert.startswith("launch at login failed: "):
                self.alert = ""
        except Exception as problem:
            said = self.alert = f"launch at login failed: {problem}"
        self.said = said
        self.redraw()
        if self.alert == said and self.icon.HAS_NOTIFICATION:
            self.icon.notify(said[:255], "lmp")

    def close(self):
        self.stopping.set()
        self.wake.set()
        on_main(self.icon.stop)

    def menu(self):
        import pystray
        item, separator = pystray.MenuItem, pystray.Menu.SEPARATOR
        idle = lambda _: self.state is not None and not self.busy.locked() and not self.stopping.is_set()

        def plan(n):
            # Enabled with no action, so a screen reader reads the line rather than calling it unavailable. The first
            # line, how long ago the plans were read, reads them again when clicked.
            text = lambda _: (self.plan_lines() + [""] * PLAN_LINES)[n]
            visible = lambda _: self.state == "running" and n < len(self.plan_lines())
            if n == 0:
                return item(text, lambda: self.wake.set(), enabled=lambda _: not self.reading.locked(), visible=visible)
            return item(text, None, visible=visible)
        def provider_error(name):
            def text(_):
                return self.provider_alerts().get(name, "").split("\n", 1)[0][:100]
            return item(text, None, visible=lambda _: bool(text(None)))

        return pystray.Menu(
            item(lambda _: self.alert.splitlines()[-1][:100] if self.alert else "", None,
                 visible=lambda _: bool(self.alert)),
            item(lambda _: self.status(), None, visible=lambda _: self.state == "not answering" and not self.alert),
            *(provider_error(name) for name in PLANS.values()),
            separator,
            *(plan(n) for n in range(PLAN_LINES)),
            separator,
            item(lambda _: f"Close {self.idle_sessions()} idle Claude session{'s' * (self.idle_sessions() != 1)}",
                 lambda: self.act("close-idle"), enabled=lambda _: self.idle_sessions() > 0 and idle(_),
                 visible=lambda _: isinstance(self.counts, dict) and "Claude" in self.shown),
            separator,
            item(lambda _: f"Host: {self.url()}", lambda: self.copy_url()),
            item("Open log", lambda: opened(daemon.log_file(self.args.port)),
                 enabled=lambda _: daemon.log_file(self.args.port).exists()),
            item("Open config.toml", lambda: opened(self.args.config),
                 enabled=lambda _: os.path.exists(self.args.config)),
            item("Launch at login", lambda: self.toggle_login(), checked=lambda _: login.enabled(),
                 visible=login.supported()),
            separator,
            item("Quit", lambda: self.act("quit"), enabled=idle),
        )

    def run(self):
        import pystray
        self.icon = pystray.Icon("lmp", image("stopped"), "lmp", self.menu())
        self.icon.run(setup=self.watch)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lmp", description=__doc__.split("\n")[0])
    parser.add_argument("--host", help="the address to listen on (default: [proxy] host in config.toml, else 127.0.0.1)")
    parser.add_argument("--port", type=int, help="the port to listen on (default: [proxy] port in config.toml, else 8797)")
    parser.add_argument("--config", default=str(HOME / "config.toml"), help="settings file (default: ~/.lmp/config.toml)")
    parser.add_argument("--plans-every", type=float, default=15, help="minutes between plan readings (default: 15)")
    parser.add_argument("--updated", help=argparse.SUPPRESS)  # how the update that started this tray went
    parser.add_argument("--update-failed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    args.plans_every = max(args.plans_every, 1)
    prepared()
    Tray(args).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

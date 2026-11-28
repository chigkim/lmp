"""lmp-tray: a tray icon on Windows and macOS that starts, stops and watches the background gateway.

    lmp-tray [--host ADDR] [--port N] [--config PATH] [--plans-every MINUTES]

The icon is green while the gateway answers, red when its process lives but its port does not answer, amber while a
start or stop runs, and grey when it is stopped. The menu starts, stops and restarts it as `lmp start`, `lmp stop` and
`lmp restart` do, and opens its console log and config.toml. Quitting the tray leaves the gateway as it is.

The address and port are config.toml's [proxy] host and port, as for `lmp`, unless --host or --port is given. They are
read when the tray starts and on Start and Restart; Restart stops the gateway where it was and starts it anew.

While the gateway runs, the menu says how many Claude sessions it holds open, each a `claude` process, and how many
are busy: mid-reply, or waiting on tools their client runs. Close idle Claude sessions closes the rest, which only
costs their next request a fresh start; Restart closes them all. The Codex side keeps no process to close.

The menu also lists what the Claude and Codex plans' windows have left: percent left, and when each resets. They are
read every 15 minutes unless --plans-every says otherwise, and on Refresh plans. Codex costs nothing to read; Claude
costs nothing while its usage endpoint answers, and a one-word Haiku call when it does not.
"""
import argparse
import contextlib
import io
import os
import sys
import threading
import time
from datetime import datetime

from . import daemon, plans
from .home import HOME
from .systray import on_main, opened, prepared

POLL = 3  # seconds between status checks
TIP = 127  # Windows cuts a tooltip at 127 characters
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
        self.args, self.said = args, ""
        self.reconfigure()
        self.state, self.pid = None, None  # no state yet, so the first check shows one
        self.counts = None  # the gateway's Claude sessions, {"open": n, "busy": n}, or why they could not be counted
        self.busy = threading.Lock()
        self.drawing = threading.RLock()  # the two watch loops and a menu command all redraw; pystray takes one at a time
        self.stopping = threading.Event()
        self.icon = None
        self.every = args.plans_every * 60
        self.report, self.read_at, self.problem = None, None, ""
        self.reading = threading.Lock()
        self.wake = threading.Event()

    def reconfigure(self):
        """Take up config.toml's host and port; a config.toml that cannot be read keeps the last and says why."""
        try:
            self.args = daemon.configured(self.given)
            if self.said.startswith(("cannot read ", "[proxy] ")):
                self.said = ""
        except ValueError as problem:
            self.said = str(problem)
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
            if (state, counts) == (self.state, self.counts) and not force:
                return
            self.state, self.counts = state, counts
            self.redraw()

    def count(self):
        try:
            return daemon.asked(self.args, "/lmp/sessions")["claude"]
        except (OSError, LookupError, TypeError) as problem:
            return f"could not count sessions: {problem}"

    def sessions_line(self):
        if isinstance(self.counts, dict):
            return f"Claude sessions: {self.counts['open']} open, {self.counts['busy']} busy"
        return self.counts or ""

    def idle_sessions(self):
        return self.counts["open"] - self.counts["busy"] if isinstance(self.counts, dict) else 0

    def redraw(self):
        with self.drawing:
            picture, title = image(self.state or "stopped"), self.tooltip()
            on_main(lambda: self.draw(picture, title))

    def tooltip(self):
        windows = [f"{label} {window.left}%" for label, window in plans.labelled(self.report)] if self.report else []
        text = f"lmp: {self.status()}" + ("\n" + ", ".join(windows) if windows else "")
        return text if len(text) <= TIP else text[:TIP - 3] + "..."

    def draw(self, picture, title):
        self.icon.icon, self.icon.title = picture, title
        self.icon.update_menu()

    def status(self):
        where = daemon.url(self.args.host, self.args.port)
        return {"running": f"running at {where}, pid {self.pid}",
                "not answering": f"pid {self.pid} is not answering on port {self.args.port}",
                "busy": "working...", "stopped": f"stopped (port {self.args.port})"}.get(self.state, "checking...")

    def watch(self, icon):
        icon.visible = True
        threading.Thread(target=self.watch_plans, daemon=True).start()
        while not self.stopping.is_set():
            try:
                self.show()
            except Exception as problem:  # a failed check must not end the loop that shows the next one
                self.said = f"could not check: {problem}"
            self.stopping.wait(POLL)

    def plan_lines(self):
        """The menu's plan lines: when they were read, one a window, then any plan that could not be read."""
        if self.reading.locked() and not self.report:
            return ["Plans: reading..."]
        when = self.read_at.strftime("%I:%M %p").lstrip("0") if self.read_at else "not yet"
        head = f"Plans, read at {when}" + (", reading again..." if self.reading.locked() else "")
        if self.problem:
            head += f"; the last reading failed: {self.problem}"
        if not self.report:
            return [head]
        return [head] + [window_line(label, window) for label, window in plans.labelled(self.report)] + \
            plans.unread(self.report)

    def read_plans(self):
        """Read every plan now, unless a reading is already going; the last reading is kept if this one fails."""
        if not self.reading.acquire(blocking=False):
            return
        try:
            self.redraw()
            try:
                self.report, self.read_at, self.problem = plans.asked(), datetime.now(), ""
            except Exception as problem:
                self.problem = str(problem)[:100]
        finally:
            self.reading.release()
        self.redraw()

    def watch_plans(self):
        while not self.stopping.is_set():
            self.read_plans()
            self.wake.wait(self.every)
            self.wake.clear()

    def act(self, command):
        """Run `lmp start`, `stop` or `restart` off the menu's thread, and say what it printed."""
        def run():
            if not self.busy.acquire(blocking=False):
                return
            try:
                self.show()
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    try:
                        if command == "close-idle":
                            closed = daemon.asked(self.args, "/lmp/sessions/close-idle", "POST")["closed"]
                            print(f"closed {closed} idle Claude session{'s' * (closed != 1)}")
                        elif command == "stop":
                            daemon.stop(self.args)
                        else:  # start, or restart: stop it where it is, then start it where config.toml says
                            if command == "restart":
                                daemon.stop(self.args)
                            self.reconfigure()
                            daemon.start(self.args)
                    except Exception as problem:
                        print(f"{command} failed: {problem}")
                self.said = out.getvalue().strip()
            finally:
                self.busy.release()
            self.show(force=True)  # the state may be the same, but what the command said is new
            if self.said and self.icon.HAS_NOTIFICATION:
                self.icon.notify(self.said[:255], f"lmp {command}")
        threading.Thread(target=run, daemon=True).start()

    def quit(self, icon):
        self.stopping.set()
        self.wake.set()
        icon.stop()

    def menu(self):
        import pystray
        item, separator = pystray.MenuItem, pystray.Menu.SEPARATOR
        up = lambda _: self.state in ("running", "not answering")
        idle = lambda _: self.state != "busy"

        def plan(n):
            # Enabled with no action, so a screen reader reads the line rather than calling it unavailable.
            return item(lambda _: (self.plan_lines() + [""] * PLAN_LINES)[n], None,
                        visible=lambda _: n < len(self.plan_lines()))
        return pystray.Menu(
            item(lambda _: self.status(), None),
            item(lambda _: self.said.splitlines()[-1][:100] if self.said else "", None,
                 visible=lambda _: bool(self.said)),
            separator,
            *(plan(n) for n in range(PLAN_LINES)),
            item("Refresh plans", lambda: self.wake.set(), enabled=lambda _: not self.reading.locked()),
            separator,
            item("Start", lambda: self.act("start"), enabled=lambda _: self.state == "stopped", default=True),
            item("Stop", lambda: self.act("stop"), enabled=lambda _: up(_) and idle(_)),
            item("Restart", lambda: self.act("restart"), enabled=lambda _: up(_) and idle(_)),
            separator,
            item(lambda _: self.sessions_line(), None, visible=lambda _: self.counts is not None),
            item(lambda _: f"Close {self.idle_sessions()} idle Claude session{'s' * (self.idle_sessions() != 1)}",
                 lambda: self.act("close-idle"), enabled=lambda _: self.idle_sessions() > 0 and idle(_),
                 visible=lambda _: isinstance(self.counts, dict)),
            separator,
            item("Open log", lambda: opened(daemon.log_file(self.args.port)),
                 enabled=lambda _: daemon.log_file(self.args.port).exists()),
            item("Open config.toml", lambda: opened(self.args.config),
                 enabled=lambda _: os.path.exists(self.args.config)),
            separator,
            item("Quit tray (the gateway keeps running)", self.quit),
        )

    def run(self):
        import pystray
        self.icon = pystray.Icon("lmp", image("stopped"), "lmp", self.menu())
        self.icon.run(setup=self.watch)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lmp-tray", description=__doc__.split("\n")[0])
    parser.add_argument("--host", help="the address to listen on (default: [proxy] host in config.toml, else 127.0.0.1)")
    parser.add_argument("--port", type=int, help="the port to listen on (default: [proxy] port in config.toml, else 8797)")
    parser.add_argument("--config", default=str(HOME / "config.toml"), help="settings file (default: ~/.lmp/config.toml)")
    parser.add_argument("--plans-every", type=float, default=15, help="minutes between plan readings (default: 15)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    args.plans_every = max(args.plans_every, 1)
    prepared()
    Tray(args).run()
    return 0

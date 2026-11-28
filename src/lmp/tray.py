"""lmp-tray: a tray icon on Windows and macOS that starts, stops and watches the background gateway.

    lmp-tray [--host 127.0.0.1] [--port 8797] [--config PATH]

The icon is green while the gateway answers, red when its process lives but its port does not answer, amber while a
start or stop runs, and grey when it is stopped. The menu starts, stops and restarts it as `lmp start`, `lmp stop` and
`lmp restart` do, and opens its console log and config.toml. Quitting the tray leaves the gateway as it is.
"""
import argparse
import contextlib
import io
import os
import subprocess
import sys
import threading

from . import daemon
from .home import HOME

POLL = 3  # seconds between status checks
COLORS = {"running": (46, 160, 67), "not answering": (200, 50, 50), "busy": (230, 160, 0), "stopped": (128, 128, 128)}


def windowless():
    """On Windows the tray runs as pythonw.exe, with no console, so each console program it runs (taskkill on stop)
    would open a window of its own. Give every child this process starts no window instead."""
    if sys.platform != "win32":
        return
    original = subprocess.Popen.__init__

    def hidden(self, *args, creationflags=0, **kwargs):
        original(self, *args, creationflags=creationflags | subprocess.CREATE_NO_WINDOW, **kwargs)
    subprocess.Popen.__init__ = hidden


def opened(path):
    """Open PATH in the app the system gives its type."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


def image(state):
    from PIL import Image, ImageDraw
    picture = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(picture).ellipse((6, 6, 58, 58), fill=COLORS[state] + (255,), outline=(255, 255, 255, 255), width=4)
    return picture


class Tray:
    def __init__(self, args):
        self.args = args
        self.state, self.pid, self.said = None, None, ""  # no state yet, so the first check shows one
        self.busy = threading.Lock()
        self.stopping = threading.Event()
        self.icon = None

    def read(self):
        """The gateway's state now, from its pid file and its port."""
        if self.busy.locked():
            return "busy", self.pid
        pid = daemon.running(self.args.port)
        if not pid:
            return "stopped", None
        return ("running" if daemon.listening(self.args.host, self.args.port) else "not answering"), pid

    def show(self):
        state, self.pid = self.read()
        if state == self.state:
            return
        self.state = state
        self.icon.icon = image(state)
        self.icon.title = f"lmp: {self.status()}"[:127]  # Windows cuts a tooltip at 127 characters
        self.icon.update_menu()

    def status(self):
        where = daemon.url(self.args.host, self.args.port)
        return {"running": f"running at {where}, pid {self.pid}",
                "not answering": f"pid {self.pid} is not answering on port {self.args.port}",
                "busy": "working...", "stopped": f"stopped (port {self.args.port})"}.get(self.state, "checking...")

    def watch(self, icon):
        icon.visible = True
        while not self.stopping.is_set():
            try:
                self.show()
            except Exception as problem:  # a failed check must not end the loop that shows the next one
                self.icon.title = f"lmp: could not check: {problem}"[:127]
            self.stopping.wait(POLL)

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
                        getattr(daemon, command)(self.args)
                    except Exception as problem:
                        print(f"{command} failed: {problem}")
                self.said = out.getvalue().strip()
            finally:
                self.busy.release()
            self.show()
            self.icon.update_menu()
            if self.said and self.icon.HAS_NOTIFICATION:
                self.icon.notify(self.said[:255], f"lmp {command}")
        threading.Thread(target=run, daemon=True).start()

    def quit(self, icon):
        self.stopping.set()
        icon.stop()

    def menu(self):
        import pystray
        item, separator = pystray.MenuItem, pystray.Menu.SEPARATOR
        up = lambda _: self.state in ("running", "not answering")
        idle = lambda _: self.state != "busy"
        return pystray.Menu(
            item(lambda _: self.status(), None, enabled=False),
            item(lambda _: self.said.splitlines()[-1][:100] if self.said else "", None, enabled=False,
                 visible=lambda _: bool(self.said)),
            separator,
            item("Start", lambda: self.act("start"), enabled=lambda _: self.state == "stopped", default=True),
            item("Stop", lambda: self.act("stop"), enabled=lambda _: up(_) and idle(_)),
            item("Restart", lambda: self.act("restart"), enabled=lambda _: up(_) and idle(_)),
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
    parser.add_argument("--host", default="127.0.0.1", help="the address `lmp start` is given (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8797)
    parser.add_argument("--config", default=str(HOME / "config.toml"), help="settings file (default: ~/.lmg/config.toml)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    windowless()
    Tray(args).run()
    return 0

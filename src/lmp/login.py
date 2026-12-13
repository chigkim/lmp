"""Launch at login: start the tray when the user logs in, on macOS with a LaunchAgent and on Windows with a Run value.

On macOS the agent is ~/Library/LaunchAgents/com.chigkim.lmp.plist. It runs the tray once at login in the GUI session,
with the PATH it was installed from, so the tray finds claude, codex and uv. It does not restart a tray that quits, and
it leaves the gateway and the updater, which the tray starts in their own sessions, running when the tray exits. Its
output goes to ~/.lmp/login.log.

On Windows it is the `lmp` value under HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.

Installing does not start a second tray now, and uninstalling does not stop this one; both take effect at the next login.
"""
import os
import pathlib
import plistlib
import subprocess
import sys

from .home import HOME

LABEL = "com.chigkim.lmp"
AGENT = pathlib.Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG = HOME / "login.log"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "lmp"


def supported():
    return sys.platform in ("darwin", "win32")


def enabled():
    """Whether the tray starts at login."""
    if sys.platform == "darwin":
        return AGENT.exists()
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_VALUE)
            return True
        except OSError:  # no value, or a key this user cannot read: the menu shows it unchecked
            return False
    return False


def enable(command):
    """Start COMMAND, a list of arguments, at login."""
    if sys.platform == "darwin":
        agent = {
            "Label": LABEL,
            "ProgramArguments": list(command),
            "WorkingDirectory": str(pathlib.Path.home()),
            "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")},
            "LimitLoadToSessionType": "Aqua",
            "ProcessType": "Interactive",
            "RunAtLoad": True,
            "AbandonProcessGroup": True,
            "StandardOutPath": str(LOG),
            "StandardErrorPath": str(LOG),
        }
        AGENT.parent.mkdir(parents=True, exist_ok=True)
        HOME.mkdir(parents=True, exist_ok=True)
        with open(AGENT, "wb") as out:
            plistlib.dump(agent, out)
    elif sys.platform == "win32":
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
    else:
        raise OSError(f"launch at login is not supported on {sys.platform}")


def disable():
    """Stop starting the tray at login. The agent stays loaded until logout, but it has already run and runs no more."""
    if sys.platform == "darwin":
        AGENT.unlink(missing_ok=True)
    elif sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, RUN_VALUE)
        except FileNotFoundError:
            pass

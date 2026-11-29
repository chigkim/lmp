"""The tray's Update: upgrade the lmp tool with `uv tool upgrade lmp`, then start the gateway and the tray again.

    python -I -m lmp.update --wait PID --uv PATH [--gateway HOST PORT CONFIG] -- TRAY-COMMAND...

The tray starts this and quits, and so does the gateway, because Windows will not let uv replace a program or a DLL
that a running process holds. This waits for the tray's PID to end, runs uv, starts the gateway where it was if it was
running, and starts the tray with --updated saying how it went. Its output, uv's included, is ~/.lmp/update.log.

It runs on the tool's own interpreter, which uv leaves in place, and imports only lmp.daemon, which needs the standard
library alone; -I keeps the folder it starts in off sys.path.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time
from importlib import metadata
from urllib.parse import urlsplit

from . import daemon
from .home import HOME

LOG = HOME / "update.log"
WAIT = 30  # seconds for the tray to quit
UPGRADE = 300  # seconds for uv


def git_source():
    """The repo, tracked ref and commit recorded for a uv-managed Git installation, if any."""
    if not (pathlib.Path(sys.prefix) / "uv-receipt.toml").is_file():
        return None
    try:
        info = json.loads(metadata.distribution("lmp").read_text("direct_url.json") or "{}")
        url = info["url"]
        remote = urlsplit(url)
        vcs = info["vcs_info"]
        commit = vcs["commit_id"]
        revision = vcs.get("requested_revision")
        if remote.scheme not in ("https", "ssh") or not remote.hostname or vcs["vcs"] != "git":
            return None
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            return None
        ref = revision or "HEAD"
        if ref != "HEAD" and not ref.startswith("refs/heads/"):
            ref = f"refs/heads/{ref}"
        return url, ref, commit
    except (OSError, ValueError, KeyError, TypeError, AttributeError, metadata.PackageNotFoundError):
        return None


def available(source):
    """Check the tracked branch without fetching or installing anything. An unverified update stays hidden."""
    url, ref, installed = source
    flags = subprocess.CREATE_NO_WINDOW if daemon.WINDOWS else 0
    try:
        done = subprocess.run(["git", "ls-remote", "--exit-code", "--", url, ref], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=10, creationflags=flags,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
    except (OSError, subprocess.TimeoutExpired):
        return False
    if done.returncode != 0:
        return False
    for line in done.stdout.splitlines():
        commit, _, name = line.partition("\t")
        if name == ref and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            return commit != installed
    return False


def summary(lines):
    """What uv's upgrade came to: `+ lmp==0.1.0 (from git+...@SHA)` is the new install, `Nothing to upgrade` none."""
    for line in lines:
        if line.startswith("+ lmp=="):
            version = line[len("+ lmp=="):].split()[0]
            commit = line.rsplit("@", 1)[1].rstrip(")")[:7] if "@" in line else ""
            return f"updated lmp to {version}" + (f", commit {commit}" if commit else "")
        if line == "Nothing to upgrade":
            return "lmp is up to date"
    return lines[-1] if lines else ""


def command(argv):
    """Run ARGV with no window of its own, print what it printed, and give its exit code and its lines."""
    flags = subprocess.CREATE_NO_WINDOW if daemon.WINDOWS else 0
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=UPGRADE, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as problem:
        print(problem, flush=True)
        return 1, [str(problem)]
    out = (done.stdout or "") + (done.stderr or "")
    print(out.rstrip(), flush=True)
    return done.returncode, [line.strip() for line in out.splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lmp.update")
    parser.add_argument("--wait", type=int, required=True, help="the tray's pid, to wait for")
    parser.add_argument("--uv", required=True)
    parser.add_argument("--gateway", nargs=3, metavar=("HOST", "PORT", "CONFIG"),
                        help="the gateway was running here, so start it again")
    parser.add_argument("tray", nargs=argparse.REMAINDER, help="the command that starts the tray")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    tray = args.tray[1:] if args.tray[:1] == ["--"] else args.tray
    print(f"==== update {time.strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    deadline = time.monotonic() + WAIT
    while daemon.alive(args.wait) and time.monotonic() < deadline:
        time.sleep(0.2)
    code, lines = command([args.uv, "tool", "upgrade", "lmp"])
    failed = code != 0
    if failed:
        said = f"update failed: {lines[-1] if lines else f'uv exited with code {code}'}"
    else:
        said = summary(lines) or "uv tool upgrade lmp finished"

    if args.gateway:
        host, port, config = args.gateway
        started, how = command([daemon.python(), "-m", "lmp", "start", "--host", host, "--port", port,
                                "--config", config])
        if started != 0:
            said, failed = f"{said}; the gateway did not start: {how[-1] if how else started}", True
    if tray:
        daemon.spawn(tray + [f"--updated={said}"] + ["--update-failed"] * failed, subprocess.DEVNULL)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

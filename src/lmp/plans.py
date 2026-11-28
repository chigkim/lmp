"""What each plan's windows have left: Claude, Codex and agy, read for the tray as `lma usage` reads them.

Codex and agy are read without running a model: `codex app-server` answers `account/rateLimits/read`, and `agy models`
logs its quota. Claude is read from the endpoint its own `/usage` reads, with the CLI's login token held in memory for
the one request and never printed or stored; a tiny Haiku call is the fallback when that request fails. The three run
at once. This is lma's reader without its ledger, kept here so the tray needs no lma; a change to one belongs in both.
"""
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime


PROMPT = "Reply with the word ok and nothing else."


def kill(child):
    """Kill CHILD and everything under it. On Windows the CLI is often an npm .cmd shim, so the real process is a
    grandchild that would keep the pipes open after the shim alone was killed."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
    child.kill()


def ran(argv, timeout, cwd):
    """(exit status, stdout) of ARGV, its whole tree killed if it runs past TIMEOUT seconds."""
    child = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", cwd=cwd)
    try:
        out, _ = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill(child)
        child.communicate()
        raise RuntimeError(f"{pathlib.Path(argv[0]).stem} gave no answer in {timeout}s")
    return child.returncode, out


def cli(name):
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} is not on PATH")
    return found


def when(epoch):
    moment = datetime.fromtimestamp(epoch)
    if moment.date() == datetime.now().date():
        return moment.strftime("%I:%M %p").lstrip("0")
    return moment.strftime("%I:%M %p on %d %b").lstrip("0")


def span(seconds):
    """A length of time in its two largest units: 40m, 2h42m, 3d4h."""
    minutes = max(round(seconds / 60), 0)
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    parts = [f"{n}{unit}" for n, unit in ((days, "d"), (hours, "h"), (minutes, "m")) if n]
    return "".join(parts[:2]) or "0m"


# What each window is called in the tray, as `lma usage` names it.
LABELS = {"claude_5h": "Claude 5h", "claude_week": "Claude week",
          "claude_week_fable": "Claude Fable week", "codex_5h": "Codex 5h",
          "codex_week": "Codex week", "agy_5h": "agy Gemini 5h", "agy_week": "agy Gemini week",
          "agy_week_argon": "agy Argon week"}

WEEK = 7 * 24 * 3600
FIVE_HOURS = 5 * 3600


class Window(str):
    """A printed window line that keeps its figures for the ledger and the table."""


class Group(str):
    """The line naming one of a plan's model groups, as agy has three, above that group's windows."""


def line(label, used, resets, indent="  "):
    """One window, and how it stands against an even pace -- what would be
    left now if the window were spent evenly -- since a window used up early
    is time out of commission, and a high % left early in it is not room to
    spare. For a five-hour window that pace is 10% a half hour.
    """
    left = max(0, 100 - round(used))
    text = f"{indent}{label:<14}{left:>3}% left (resets {when(resets)}, in {span(resets - time.time())})"
    length = WEEK if label.startswith("Weekly") else FIVE_HOURS
    even = round(100 * min(max(resets - time.time(), 0), length) / length)
    margin = left - even
    text += (f"; even pace {even}%, " + (
        f"{margin}% to spare" if margin >= 0 else f"{-margin}% over pace"))
    window = Window(text)
    window.left, window.resets, window.spare = left, resets, margin
    window.kind = "week" if label.startswith("Weekly") else "5h"
    return window


CREDENTIALS = pathlib.Path.home() / ".claude" / ".credentials.json"
# On macOS the CLI keeps its login in the keychain and refreshes it there, so the file can be days stale.
KEYCHAIN = "Claude Code-credentials"
USAGE = "https://api.anthropic.com/api/oauth/usage"


class Unredirected(urllib.request.HTTPRedirectHandler):
    """No redirect is followed: urllib would copy the Authorization header to wherever it pointed."""

    def redirect_request(self, *args):
        return None


# A redirect is then an HTTPError, an OSError, and answered as any failed request is.
OPENER = urllib.request.build_opener(Unredirected)


def _keychain():
    """The login the macOS keychain holds, as JSON text, or None where there is no keychain or no entry. A failed
    or timed-out read is dropped whole, since its exception would carry whatever it had printed."""
    if sys.platform != "darwin":
        return None
    try:
        found = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN, "-w"],
                               capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return found.stdout if found.returncode == 0 else None


def _login():
    """The CLI's login that expires last, of the keychain's and the credentials file's."""
    logins = []
    for read in (_keychain, lambda: CREDENTIALS.read_text(encoding="utf-8")):
        try:
            logins.append(json.loads(read())["claudeAiOauth"])
        except (OSError, LookupError, ValueError, TypeError):
            pass
    if not logins:
        raise LookupError("no login")
    return max(logins, key=lambda login: login["expiresAt"])


def claude():
    """Claude's limits from the endpoint `/usage` reads, which is free;
    the Haiku call is kept for when that request cannot be made or fails.

    The token is read into one local, put in one header and dropped. It is
    never printed, logged or written, and nothing that fails here carries
    it: a failure is answered with its status code alone.
    """
    try:
        login = _login()
        if login["expiresAt"] / 1000 <= time.time():
            raise LookupError("expired")
        request = urllib.request.Request(USAGE, headers={
            "Authorization": "Bearer " + login["accessToken"],
            "anthropic-beta": "oauth-2025-04-20"})
        del login
        with OPENER.open(request, timeout=30) as reply:
            windows = json.load(reply)
        del request
        return claude_windows(windows)
    except (OSError, http.client.HTTPException, LookupError, ValueError,
            TypeError, AttributeError):
        # The token, the file, or the endpoint is unavailable, or its reply
        # is not the shape read above; asking with a call refreshes the
        # login as a side effect.
        return _claude_by_call()


def claude_windows(windows):
    """Read the current limits format, or legacy windows when limits is absent. Fable is a separate weekly meter."""
    if isinstance(windows.get("limits"), list):
        readings = []
        for limit in windows["limits"]:
            kind = limit.get("kind")
            model = ((limit.get("scope") or {}).get("model") or {}).get("display_name")
            if kind == "session":
                label, window_kind = "5h limit:", "5h"
            elif kind == "weekly" and not model:
                label, window_kind = "Weekly limit:", "week"
            elif kind == "weekly_scoped" and model == "Fable":
                label, window_kind = "Weekly Fable limit:", "week_fable"
            else:
                continue
            reset = limit.get("resets_at")
            window = line(label, limit["percent"],
                          unstarted(label, datetime.fromisoformat(reset).timestamp() if reset else None))
            window.kind = window_kind
            readings.append(window)
        return readings
    names = {"five_hour": "5h limit:", "seven_day": "Weekly limit:"}
    return [line(label, windows[name]["utilization"],
                 unstarted(label, windows[name]["resets_at"]
                           and datetime.fromisoformat(windows[name]["resets_at"]).timestamp()))
            for name, label in names.items() if windows.get(name)]


def unstarted(label, resets):
    """RESETS, or, for a window that has not started and so has no reset
    (null, as after five idle hours), the one it would get if it started
    now: a whole length from now."""
    if resets:
        return resets
    return time.time() + (WEEK if label.startswith("Weekly") else FIVE_HOURS)


def _claude_by_call():
    status, out = ran(
        [cli("claude"), "-p", PROMPT, "--model", "claude-haiku-4-5-20251001",
         "--output-format", "stream-json", "--verbose", "--max-turns", "1"],
        180, pathlib.Path.home())
    windows = {}
    for raw in out.splitlines():
        if '"rate_limit_event"' not in raw:
            continue
        info = json.loads(raw)["rate_limit_info"]
        for name, window in info.get("unifiedWindows", {}).items():
            windows[name] = window
    if not windows:
        return ["  no rate_limit_event in the reply "
                f"(exit {status})"]
    names = {"five_hour": "5h limit:", "seven_day": "Weekly limit:"}
    # Only the windows it names: another's label, having no `limit:`, would be read as a group header and
    # take the windows after it out of the ledger.
    return [line(names[name], window["utilization"] * 100,
                 unstarted(names[name], window.get("resetsAt")))
            for name, window in windows.items() if name in names]


def codex():
    """Codex's limits from `codex app-server`, which reads them from the
    account without running a model, so asking costs nothing."""
    server = subprocess.Popen(
        [cli("codex"), "app-server"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        encoding="utf-8", cwd=pathlib.Path.home())
    # A server that never answers would hold every reading for ever; killed,
    # its output closes and `answer` says it closed without answering.
    guard = threading.Timer(30, kill, [server])
    guard.start()
    try:
        def send(message):
            server.stdin.write(json.dumps(message) + "\n")
            server.stdin.flush()

        def answer(number):
            for raw in server.stdout:
                message = json.loads(raw)
                if message.get("id") == number:
                    return message
            raise RuntimeError("codex app-server closed without answering")

        send({"id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "usage", "version": "0"}}})
        answer(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read",
              "params": {"excludeResetCreditDetails": True}})
        reply = answer(2)
    finally:
        guard.cancel()
        kill(server)
    if "error" in reply:
        return [f"  codex refused: {reply['error'].get('message')}"]
    limits = reply["result"]["rateLimits"]
    out = []
    for key, label in (("primary", "5h limit:"),
                       ("secondary", "Weekly limit:")):
        window = limits.get(key)
        if window:
            # resetsAt is null for a window not yet started, as Claude's is.
            out.append(line(label, window["usedPercent"],
                            unstarted(label, window["resetsAt"])))
    return out


def agy():
    """agy's quota, out of the verbose log of `agy models`.

    Listing models runs no model, so this one costs nothing. At `-v=3` the
    log carries each model group's limits: a run of `... Limit Remaining`
    entries, each with its fraction and reset, closed by the group's own
    `displayName`. A limit of one model, as `Gemini 4 Argon Weekly Limit`,
    is a window of its own, `week_argon`, as Claude's Fable week is.
    """
    # `agy models` can exit before its quota request is answered, which
    # leaves the log without it; asking costs nothing, so ask again.
    # The verbose log is removed however the run ends, a timeout included,
    # since nothing promises a level-3 log holds no header worth keeping.
    for _ in range(3):
        folder = pathlib.Path(tempfile.mkdtemp())
        log = folder / "agy.log"
        try:
            ran([cli("agy"), "-v=3", "--log-file", str(log), "models"],
                120, pathlib.Path.home())
            text = (log.read_text(encoding="utf-8", errors="replace")
                    if log.exists() else "")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if "Limit Remaining" in text:
            break
    field = re.compile(r'"(displayName|resetTime|remainingFraction)": '
                       r'"?([^",\r\n]+)"?')
    # The quota is fetched more than once a run, so a later reading of a
    # group replaces the earlier one.
    groups, limits, current = {}, [], {}
    for name, value in field.findall(text):
        if name == "displayName" and value.endswith(("Limit Remaining", "Weekly Limit")):
            current = {"label": value}
            limits.append(current)
        elif name == "displayName" and limits:
            readings = []
            for limit in sorted(limits, key=lambda l: l["label"] != "Five "
                                "Hour Limit Remaining"):
                if "reset" not in limit:
                    continue
                # A fraction of nought may be left out of the log's JSON,
                # as protobuf leaves out a zero, so a limit with a reset and
                # no fraction is one used up.
                limit.setdefault("fraction", 0.0)
                model = value.split()[-1]
                scoped = not limit["label"].endswith("Limit Remaining")
                label = ("5h limit:" if limit["label"].startswith("Five")
                         else f"Weekly {model} limit:" if scoped
                         else "Weekly limit:")
                window = line(label, 100 - limit["fraction"] * 100,
                              limit["reset"], indent="    ")
                if scoped:
                    window.kind = f"week_{model.lower()}"
                readings.append(window)
            groups[value] = readings
            limits, current = [], {}
        elif name == "remainingFraction" and current:
            current["fraction"] = float(value)
        elif name == "resetTime" and current:
            current["reset"] = datetime.fromisoformat(
                value.replace("Z", "+00:00")).timestamp()
    out = []
    # The Gemini groups first, in the log's order, so Argon's sits under Gemini's rather than after Claude and GPT.
    for group, readings in sorted(groups.items(), key=lambda item: "Gemini" not in item[0]):
        out += [Group(f"  {group}")] + readings
    return out or ["  no quota in the agy log"]


def asked():
    """The printed report: the three plans asked at once."""
    with ThreadPoolExecutor(3) as pool:
        futures = {"Claude": pool.submit(claude), "Codex": pool.submit(codex),
                   "agy": pool.submit(agy)}
        report = [datetime.now().strftime("Now %I:%M %p on %d %b")
                  .replace(" 0", " ")]
        for name, future in futures.items():
            report.append(name)
            try:
                report += future.result()
            except Exception as problem:
                report.append(f"  could not ask: {problem}")
    return report


def labelled(report):
    """(label, Window) for each window the report read, in its order."""
    plan, group = "", ""
    for row in report[1:]:
        if not row.startswith(" "):
            plan, group = row, ""
        elif isinstance(row, Group):
            group = row.strip().removesuffix(" Models").removesuffix(" models")
        elif isinstance(row, Window):
            key = f"{plan.lower()}_{row.kind}" if not group or "Gemini" in group else None
            yield LABELS.get(key, " ".join(filter(None, (plan, group, row.kind)))), row


def unread(report):
    """What the report says instead of a window, each named for its plan: `Codex: could not ask: ...`."""
    said, plan = [], ""
    for row in report[1:]:
        if not row.startswith(" "):
            plan = row
        elif not isinstance(row, (Group, Window)):
            said.append(f"{plan}: {row.strip()}")
    return said

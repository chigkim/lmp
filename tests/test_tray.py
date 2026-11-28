import argparse
import time

from lmp import plans, tray


class Icon:
    HAS_NOTIFICATION = False
    icon, title = None, ""

    def update_menu(self):
        pass


def made(**options):
    args = argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15, **options)
    found = tray.Tray(args)
    found.icon = Icon()
    return found


def test_the_menu_lists_each_window_and_each_plan_that_could_not_be_read(monkeypatch):
    soon = time.time() + plans.FIVE_HOURS * 0.5
    report = ["Now", "Codex", plans.line("5h limit:", 70, soon), "Claude", "  could not ask: no answer"]
    monkeypatch.setattr(plans, "asked", lambda: report)
    shown = made()
    shown.state = "stopped"
    shown.read_plans()
    head, codex, claude = shown.plan_lines()
    assert head.startswith("Plans, read at ")
    assert codex.startswith("Codex 5h, 30%, in 2h") and ", at " in codex
    assert claude == "Claude: could not ask: no answer"
    assert shown.icon.title == "lmp: stopped (port 1)\nCodex 5h 30%"


def test_a_failed_reading_keeps_the_last_one_and_says_why(monkeypatch):
    shown = made()
    monkeypatch.setattr(plans, "asked", lambda: ["Now", "Codex", plans.line("5h limit:", 10, time.time() + 60)])
    shown.read_plans()

    def failed():
        raise RuntimeError("no network")
    monkeypatch.setattr(plans, "asked", failed)
    shown.read_plans()
    lines = shown.plan_lines()
    assert "the last reading failed: no network" in lines[0] and lines[1].startswith("Codex 5h, 90%, in ")


def test_a_long_tooltip_is_cut_to_what_windows_shows():
    shown = made()
    shown.report = ["Now", "Codex"] + [plans.line("5h limit:", 10, time.time() + 60) for _ in range(20)]
    assert len(shown.tooltip()) == tray.TIP and shown.tooltip().endswith("...")


def test_a_window_line_rounds_its_reset_to_the_minute():
    soon = (time.time() // 60 + 30) * 60 - 0.1  # 29:59.9 from the last whole minute
    line = tray.window_line("Claude 5h", plans.line("5h limit:", 5, soon))
    assert line == f"Claude 5h, 95%, in {plans.span(soon + 0.1 - time.time())}, at {plans.when(soon + 0.1)}"


def test_the_menu_counts_claude_sessions_and_closes_only_the_idle_ones(monkeypatch):
    asked = []

    def answer(args, path, method="GET"):
        asked.append((method, path))
        return {"closed": 3} if method == "POST" else {"claude": {"open": 5, "busy": 2}}
    monkeypatch.setattr(tray.daemon, "running", lambda port: 7)
    monkeypatch.setattr(tray.daemon, "listening", lambda host, port: True)
    monkeypatch.setattr(tray.daemon, "asked", answer)
    monkeypatch.setattr(tray.daemon, "stop", lambda args: asked.append("stopped"))
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    shown = made()
    shown.show()
    assert shown.sessions_line() == "Claude sessions: 5 open, 2 busy" and shown.idle_sessions() == 3
    shown.act("close-idle")
    assert ("POST", "/lmp/sessions/close-idle") in asked and "stopped" not in asked
    assert shown.said == "closed 3 idle Claude sessions"


def test_sessions_that_cannot_be_counted_say_why_and_offer_nothing_to_close(monkeypatch):
    def refused(args, path, method="GET"):
        raise OSError("the gateway refused the key in config.toml (or GATEWAY_API_KEY)")
    monkeypatch.setattr(tray.daemon, "running", lambda port: 7)
    monkeypatch.setattr(tray.daemon, "listening", lambda host, port: True)
    monkeypatch.setattr(tray.daemon, "asked", refused)
    shown = made()
    shown.show()
    assert shown.sessions_line().startswith("could not count sessions: the gateway refused the key")
    assert shown.idle_sessions() == 0

import argparse
import time
from datetime import timedelta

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
    found.find = False  # no harness asked for its models unless a test says so
    return found


def test_the_menu_lists_each_window_and_each_plan_that_could_not_be_read(monkeypatch):
    soon = time.time() + plans.FIVE_HOURS * 0.5
    report = ["Now", "Codex", plans.line("5h limit:", 70, soon), "Claude", "  could not ask: no answer"]
    monkeypatch.setattr(plans, "asked", lambda names: report)
    shown = made()
    shown.state = "stopped"
    shown.read_plans()
    head, codex = shown.plan_lines()
    assert head == "Refreshed Plans just now"
    assert codex.startswith("Codex 5h, 30%, in 2h") and ", at " in codex
    assert shown.icon.title == "stopped"
    menu = shown.menu()
    labels = [item.text for item in menu]
    assert "stopped" not in labels
    assert "Claude: could not ask: no answer" in labels
    plan_items = [item for item in menu.items if item.text in (head, codex)]
    assert len(plan_items) == 2 and not any(item.visible for item in plan_items)
    shown.state = "running"
    shown.redraw()
    assert shown.icon.title == "Codex 5h 30%"
    assert all(item.visible for item in plan_items)
    assert not {"Start", "Stop", "Listening", "checking..."}.intersection(item.text for item in menu)


def test_a_failed_reading_keeps_the_last_one_and_says_why(monkeypatch):
    shown = made()
    monkeypatch.setattr(plans, "asked", lambda names: ["Now", "Codex", plans.line("5h limit:", 10, time.time() + 60)])
    shown.read_plans()

    def failed(names):
        raise RuntimeError("no network")
    monkeypatch.setattr(plans, "asked", failed)
    shown.read_plans()
    lines = shown.plan_lines()
    assert "the last refresh failed: no network" in lines[0] and lines[1].startswith("Codex 5h, 90%, in ")


def test_a_long_tooltip_is_cut_to_what_windows_shows():
    shown = made()
    shown.state = "running"
    assert shown.tooltip() == "lmp"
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
    assert shown.state == "running" and shown.idle_sessions() == 3
    shown.act("close-idle")
    assert ("POST", "/lmp/sessions/close-idle") in asked and "stopped" not in asked
    assert shown.said == "closed 3 idle Claude sessions" and shown.alert == ""


def test_the_host_line_copies_the_gateway_url_and_says_so(monkeypatch):
    copied, said = [], []
    monkeypatch.setattr(tray, "copied", copied.append)
    shown = made()
    shown.icon.HAS_NOTIFICATION = True
    shown.icon.notify = lambda text, title: said.append(text)
    labels = [item.text for item in shown.menu()]
    assert labels[labels.index("Open log") - 1] == "Host: http://127.0.0.1:1/v1"
    shown.copy_url()
    assert copied == ["http://127.0.0.1:1/v1"] and said == ["copied http://127.0.0.1:1/v1"]
    monkeypatch.setattr(tray, "copied", lambda text: (_ for _ in ()).throw(OSError("no clip")))
    shown.copy_url()
    assert said[-1] == "could not copy http://127.0.0.1:1/v1: no clip"


def test_sessions_that_cannot_be_counted_say_why_and_offer_nothing_to_close(monkeypatch):
    def refused(args, path, method="GET"):
        raise OSError("the gateway refused the key in config.toml (or GATEWAY_API_KEY)")
    monkeypatch.setattr(tray.daemon, "running", lambda port: 7)
    monkeypatch.setattr(tray.daemon, "listening", lambda host, port: True)
    monkeypatch.setattr(tray.daemon, "asked", refused)
    shown = made()
    shown.show()
    assert shown.counts.startswith("could not count sessions: the gateway refused the key")
    assert shown.idle_sessions() == 0


def test_the_plans_line_says_how_long_ago_they_were_read():
    shown = made()
    assert shown.plan_lines() == ["Refresh Plans"]
    shown.report, shown.read_at = ["Now"], tray.datetime.now() - timedelta(minutes=5, seconds=20)
    assert shown.plan_lines()[0] == "Refreshed Plans 5m ago"


def test_only_a_failed_command_is_shown_in_the_menu(monkeypatch):
    monkeypatch.setattr(tray.daemon, "running", lambda port: None)
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    monkeypatch.setattr(tray.daemon, "configured", lambda given: given)
    monkeypatch.setattr(tray.daemon, "start", lambda args: print("already running on port 1, pid 7") or 0)
    shown = made()
    shown.act("start")
    assert shown.said and shown.alert == ""
    monkeypatch.setattr(tray.daemon, "start", lambda args: print("the gateway exited with code 1") or 1)
    shown.act("start")
    assert shown.alert == "Could not start gateway: the gateway exited with code 1"
    assert shown.alert in [item.text for item in shown.menu()]


def test_a_failed_quit_leaves_the_tray_open(monkeypatch):
    monkeypatch.setattr(tray.daemon, "running", lambda port: None)
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    monkeypatch.setattr(tray.daemon, "stop", lambda args: print("could not stop the gateway") or 1)
    shown = made()
    shown.act("quit")
    assert shown.alert == "could not stop the gateway"
    assert not shown.stopping.is_set()


def test_only_the_plans_whose_provider_lists_models_are_read_and_shown(monkeypatch):
    read = []
    monkeypatch.setattr(tray.daemon, "listed", lambda: {"anthropic": RuntimeError("not logged in"), "openai": ["m"]})
    monkeypatch.setattr(plans, "asked", lambda names: read.append(names) or
                        ["Now", "Codex", plans.line("5h limit:", 70, time.time() + 600)])
    shown = made()
    shown.find = True
    notified = []
    shown.icon.HAS_NOTIFICATION = True
    shown.icon.notify = lambda message, title: notified.append(message)
    shown.read_plans()
    assert read == [("Codex",)] and shown.shown == {"Codex"}
    error = "Claude: could not list models: not logged in"
    assert error in [item.text for item in shown.menu()]
    assert notified == [error]
    assert [line.split(",")[0] for line in shown.plan_lines()[1:]] == ["Codex 5h"]
    shown.counts = {"open": 1, "busy": 0}
    close = next(i for i in shown.menu().items if "idle Claude" in str(i.text))
    assert not close.visible
    monkeypatch.setattr(tray.daemon, "listed", lambda: (_ for _ in ()).throw(AssertionError("asked again")))
    shown.read_plans()
    assert read[-1] == ("Codex",)  # the providers are asked once, not at every reading
    assert notified == [error]


def test_with_no_provider_listing_models_both_plans_are_read(monkeypatch):
    monkeypatch.setattr(tray.daemon, "listed", lambda: {"anthropic": [], "openai": OSError("no login")})
    assert made().available() == {"Claude", "Codex"}


def test_launch_at_login_installs_the_tray_command_and_uninstalls_it(monkeypatch, tmp_path):
    import plistlib
    from lmp import login
    monkeypatch.setattr(login.sys, "platform", "darwin")
    monkeypatch.setattr(login, "AGENT", tmp_path / "LaunchAgents" / "com.chigkim.lmp.plist")
    monkeypatch.setattr(login, "HOME", tmp_path / "lmp")
    shown = made()
    item = next(i for i in shown.menu().items if i.text == "Launch at login")
    assert item.visible and not item.checked
    shown.toggle_login()
    agent = plistlib.loads(login.AGENT.read_bytes())
    assert agent["ProgramArguments"] == shown.command() and agent["RunAtLoad"] and "KeepAlive" not in agent
    assert item.checked and shown.said == "lmp will launch at login"
    shown.toggle_login()
    assert not login.AGENT.exists() and not item.checked and shown.said == "lmp will not launch at login"


def test_a_failed_launch_at_login_is_shown_in_the_menu(monkeypatch):
    from lmp import login
    monkeypatch.setattr(login, "enabled", lambda: False)
    monkeypatch.setattr(login, "enable", lambda command: (_ for _ in ()).throw(PermissionError("denied")))
    shown = made()
    shown.toggle_login()
    assert shown.alert == "launch at login failed: denied"
    assert shown.alert in [item.text for item in shown.menu()]


def test_launch_at_login_notifies_only_a_failure(monkeypatch):
    from lmp import login
    said = []
    monkeypatch.setattr(login, "enabled", lambda: False)
    monkeypatch.setattr(login, "enable", lambda command: None)
    shown = made()
    shown.icon.HAS_NOTIFICATION = True
    shown.icon.notify = lambda text, title: said.append(text)
    shown.toggle_login()
    assert said == []
    monkeypatch.setattr(login, "enable", lambda command: (_ for _ in ()).throw(PermissionError("denied")))
    shown.toggle_login()
    assert said == ["launch at login failed: denied"]

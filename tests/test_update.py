import argparse
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from lmp import tray, update


REPO = "https://github.com/chigkim/lmp"
OLD, NEW = "a" * 40, "b" * 40


@pytest.mark.parametrize(("revision", "ref"), [(None, "HEAD"), ("main", "refs/heads/main")])
def test_git_source_requires_a_uv_tool_install_and_reads_its_installed_commit(monkeypatch, tmp_path, revision, ref):
    vcs = {"vcs": "git", "commit_id": OLD}
    if revision:
        vcs["requested_revision"] = revision
    direct_url = json.dumps({"url": REPO, "vcs_info": vcs})
    dist = SimpleNamespace(read_text=lambda name: direct_url if name == "direct_url.json" else None)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(update.metadata, "distribution", lambda name: dist)
    assert update.git_source() is None
    (tmp_path / "uv-receipt.toml").touch()
    assert update.git_source() == (REPO, ref, OLD)
    dist.read_text = lambda name: None
    assert update.git_source() is None


@pytest.mark.parametrize(("code", "output", "expected"), [
    (0, f"{NEW}\tHEAD\n", True),
    (0, f"{OLD}\tHEAD\n", False),
    (0, f"{NEW}\trefs/heads/HEAD\n", False),
    (0, "not-a-commit\tHEAD\n", False),
    (128, "", False),
])
def test_update_available_requires_a_different_commit_for_the_tracked_ref(monkeypatch, code, output, expected):
    def ls_remote(argv, **options):
        assert argv == ["git", "ls-remote", "--exit-code", "--", REPO, "HEAD"]
        assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"
        return subprocess.CompletedProcess(argv, code, stdout=output)

    monkeypatch.setattr(update.subprocess, "run", ls_remote)
    assert update.available((REPO, "HEAD", OLD)) is expected


@pytest.mark.parametrize(("found", "accept", "expected"), [
    (False, False, ["check"]),
    (True, False, ["check", "prompt"]),
    (True, True, ["check", "prompt", "update"]),
])
def test_startup_checks_once_and_only_updates_if_the_user_accepts(monkeypatch, found, accept, expected):
    shown = tray.Tray(argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15.0))
    shown.icon = SimpleNamespace(HAS_NOTIFICATION=False)
    calls = []
    monkeypatch.setattr(tray, "on_main", lambda job: job())
    monkeypatch.setattr(tray.daemon, "start", lambda args: 0)
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: SimpleNamespace(start=target))
    monkeypatch.setattr(update, "git_source", lambda: (REPO, "HEAD", OLD))
    monkeypatch.setattr(update, "available", lambda source: calls.append("check") or found)
    monkeypatch.setattr(tray, "confirm_update", lambda: calls.append("prompt") or accept)
    monkeypatch.setattr(shown, "show", lambda **kwargs: None)

    def upgrade():
        assert not shown.busy.locked()
        calls.append("update")

    monkeypatch.setattr(shown, "update", upgrade)
    shown.act("start")
    assert calls == expected
    assert "Update lmp" not in [item.text for item in shown.menu().items]


def test_an_updater_relaunch_does_not_offer_another_update(monkeypatch):
    shown = tray.Tray(argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15.0,
                                          updated="update failed: no network", update_failed=True))
    monkeypatch.setattr(update, "git_source", lambda: pytest.fail("should not check on updater relaunch"))
    shown.check_update()


def test_the_helper_runs_uv_then_starts_the_gateway_and_the_tray_saying_how_it_went(monkeypatch):
    ran, spawned = [], []
    upgraded = ["Reinstalled lmp v0.1.0", "- lmp==0.1.0 (from git+https://github.com/chigkim/lmp@fbb8a84722)",
                "+ lmp==0.1.0 (from git+https://github.com/chigkim/lmp@cde2875801)", "Installed 2 executables: lmp, lmp-tray"]
    answers = {"uv": (0, upgraded), sys.executable: (0, ["started"])}
    monkeypatch.setattr(update.daemon, "alive", lambda pid: False)
    monkeypatch.setattr(update.daemon, "python", lambda: sys.executable)
    monkeypatch.setattr(update, "command", lambda argv: ran.append(argv) or answers[argv[0]])
    monkeypatch.setattr(update.daemon, "spawn", lambda argv, out: spawned.append(argv))
    assert update.main(["--wait", "7", "--uv", "uv", "--gateway", "127.0.0.1", "1", "c.toml", "--", "tray", "-x"]) == 0
    assert ran == [["uv", "tool", "upgrade", "lmp"],
                   [sys.executable, "-m", "lmp", "start", "--host", "127.0.0.1", "--port", "1", "--config", "c.toml"]]
    assert spawned == [["tray", "-x", "--updated=updated lmp to 0.1.0, commit cde2875"]]


def test_an_upgrade_with_nothing_new_says_lmp_is_up_to_date():
    assert update.summary(["Updated https://github.com/chigkim/lmp (cde2875)", "Nothing to upgrade"]) == \
        "lmp is up to date"


def test_a_failed_upgrade_still_starts_the_tray_and_says_it_failed(monkeypatch):
    spawned = []
    monkeypatch.setattr(update.daemon, "alive", lambda pid: False)
    monkeypatch.setattr(update, "command", lambda argv: (2, ["error: failed to remove file lmp-tray.exe"]))
    monkeypatch.setattr(update.daemon, "spawn", lambda argv, out: spawned.append(argv))
    assert update.main(["--wait", "7", "--uv", "uv", "--", "tray"]) == 1
    assert spawned == [["tray", "--updated=update failed: error: failed to remove file lmp-tray.exe", "--update-failed"]]


def test_the_tray_stops_the_gateway_hands_over_to_the_helper_and_quits(monkeypatch, tmp_path):
    spawned, stopped, closed = [], [], []
    monkeypatch.setattr(tray.shutil, "which", lambda name: "C:/uv.exe")
    monkeypatch.setattr(tray.daemon, "running", lambda port: 7)
    monkeypatch.setattr(tray.daemon, "stop", lambda args: stopped.append(args.port) or 0)
    monkeypatch.setattr(tray.daemon, "spawn", lambda argv, out: spawned.append(argv))
    monkeypatch.setattr(tray.daemon, "python", lambda: "py")
    monkeypatch.setattr(tray.update, "LOG", tmp_path / "update.log")
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    monkeypatch.setattr(tray, "on_main", lambda job: job())
    args = argparse.Namespace(host=None, port=None, config="c.toml", plans_every=15.0)
    shown = tray.Tray(args)
    shown.args = argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15.0)
    shown.icon = type("Icon", (), {"stop": lambda self: closed.append(True)})()
    shown.update()
    assert stopped == [1] and closed == [True]
    helper, tray_command = spawned[0][:spawned[0].index("--")], spawned[0][spawned[0].index("--") + 1:]
    assert helper[:4] == ["py", "-I", "-m", "lmp.update"] and "C:/uv.exe" in helper
    assert "--gateway" not in helper  # the relaunched tray starts the gateway
    assert tray_command == [sys.executable, "-I", "-m", "lmp.tray", "--config", "c.toml", "--plans-every", "15.0"]


def test_the_tray_without_uv_says_so_and_stays(monkeypatch):
    monkeypatch.setattr(tray.shutil, "which", lambda name: None)
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    monkeypatch.setattr(tray.daemon, "running", lambda port: None)
    shown = tray.Tray(argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15.0))
    shown.icon = type("I", (), {"HAS_NOTIFICATION": False, "icon": None, "title": "", "update_menu": lambda self: None})()
    shown.update()
    assert shown.alert == "update failed: uv is not on PATH" and not shown.busy.locked()


def test_a_tray_started_by_an_update_shows_how_it_went():
    args = argparse.Namespace(host="127.0.0.1", port=1, config="c.toml", plans_every=15.0,
                              updated="update failed: no network", update_failed=True)
    shown = tray.Tray(args)
    assert shown.said == shown.alert == "update failed: no network"

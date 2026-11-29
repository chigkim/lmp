import argparse

import pytest

from lmp import daemon, tray


def given(config, host=None, port=None):
    return argparse.Namespace(command="status", host=host, port=port, config=str(config))


def test_host_and_port_come_from_config_toml_and_the_command_line_wins(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[proxy]\nhost = "0.0.0.0"\nport = 9000\n', encoding="utf-8")
    assert (daemon.configured(given(config)).host, daemon.configured(given(config)).port) == ("0.0.0.0", 9000)
    both = daemon.configured(given(config, "127.0.0.2", 9001))
    assert (both.host, both.port) == ("127.0.0.2", 9001)


def test_a_config_toml_that_sets_neither_or_is_missing_gives_the_defaults(tmp_path):
    (tmp_path / "config.toml").write_text('[proxy]\napi_key = "k"\n', encoding="utf-8")
    for config in (tmp_path / "config.toml", tmp_path / "missing.toml"):
        found = daemon.configured(given(config))
        assert (found.host, found.port) == ("127.0.0.1", 8797)


@pytest.mark.parametrize("text", ['[proxy]\nport = "8797"\n', '[proxy]\nport = 0\n', '[proxy]\nhost = 1\n',
                                  '[proxy]\nport = true\n', '[proxy\n'])
def test_a_host_or_port_that_is_not_one_is_refused_by_every_command(tmp_path, capsys, text):
    config = tmp_path / "config.toml"
    config.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        daemon.configured(given(config))
    assert daemon.main(["status", "--config", str(config)]) == 2
    assert str(config) in capsys.readouterr().err


def test_the_tray_starts_and_stops_the_gateway_on_its_configured_port(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text("[proxy]\nport = 9000\n", encoding="utf-8")
    running, calls = set(), []
    monkeypatch.setattr(daemon, "running", lambda port: 123 if port in running else None)
    monkeypatch.setattr(daemon, "listening", lambda host, port: port in running)
    monkeypatch.setattr(daemon, "asked", lambda args, path, method="GET": {"claude": {"open": 0, "busy": 0}})
    monkeypatch.setattr(daemon, "start", lambda args: calls.append(("start", args.port)) or running.add(args.port))
    monkeypatch.setattr(daemon, "stop", lambda args: calls.append(("stop", args.port)) or running.discard(args.port))
    monkeypatch.setattr(tray.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    watched = tray.Tray(argparse.Namespace(host=None, port=None, config=str(config), plans_every=15))
    watched.icon = type("Icon", (), {"HAS_NOTIFICATION": False, "update_menu": lambda self: None,
                                     "stop": lambda self: calls.append(("close tray", None))})()
    monkeypatch.setattr(watched, "watch_plans", lambda: None)
    quit_item = next(item for item in watched.menu().items if item.text == "Quit tray and stop gateway")
    assert not quit_item.enabled  # startup has not run yet

    def first_poll(timeout):
        assert watched.read() == ("running", 123)
        config.write_text("[proxy]\nport = 9001\n", encoding="utf-8")
        assert quit_item.enabled
        quit_item(watched.icon)
    monkeypatch.setattr(watched.stopping, "wait", first_poll)
    watched.watch(watched.icon)
    assert calls == [("start", 9000), ("stop", 9000), ("close tray", None)]
    assert watched.read() == ("stopped", None)


def test_the_tray_says_why_it_cannot_read_config_toml_and_falls_back_to_the_defaults(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[proxy]\nport = 0\n", encoding="utf-8")
    watched = tray.Tray(argparse.Namespace(host=None, port=None, config=str(config), plans_every=15))
    assert watched.args.port == 8797 and watched.said.startswith("[proxy] port")
    config.write_text("[proxy]\nport = 9002\n", encoding="utf-8")
    watched.reconfigure()
    assert watched.args.port == 9002 and watched.said == ""

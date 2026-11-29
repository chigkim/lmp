import sys
from types import SimpleNamespace

from lmp import systray


def test_macos_menu_extra_puts_the_summary_in_its_accessible_label_not_its_tooltip(monkeypatch):
    labels = []
    button = SimpleNamespace(setAccessibilityLabel_=labels.append)

    class Icon:
        name = title = "lmp"
        _status_item = SimpleNamespace(button=lambda: button)

    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "pystray._darwin", SimpleNamespace(Icon=Icon))
        patch.setattr(systray.sys, "platform", "darwin")
        systray.stable_label()

    icon = Icon()
    icon._update_title()
    icon.title = "Claude 5h 86%, Codex week 94%"
    icon._update_title()
    assert labels == ["LMP", "LMP, Claude 5h 86%, Codex week 94%"]

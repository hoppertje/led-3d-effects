import json
from pathlib import Path
from typing import Any

import pytest

from led_3d_effects.store import Settings, SettingsError, Store, apply_patch


def test_patch_merges_and_persists(tmp_path: Path) -> None:
    changed = apply_patch(
        Settings(),
        {
            "wled": {"name": " My tree ", "host": " tree.local "},
            "params": {"slice": {"height": 0.2}},
        },
    )
    assert (changed.wled.name, changed.wled.host) == ("My tree", "tree.local")
    assert changed.wled.port == 4048
    assert changed.params["slice"] == {"height": 0.2, "width": 0.06, "color": "#ffffff"}
    Store(tmp_path).save_settings(changed)
    assert Store(tmp_path).load_settings() == changed


@pytest.mark.parametrize(
    "patch",
    [
        [],
        {"nope": 1},
        {"wled": None},
        {"wled": {"host": "http://x/"}},
        {"wled": {"host": "a..b"}},
        {"wled": {"name": "x" * 51}},
        {"wled": {"host": "x:80"}},
        {"output": {"brightness": 1.1}},
        {"output": {"fps": 61}},
        {"output": {"gamma": float("nan")}},
        {"map": {"led_count": 5001}},
        {"playback": {"effect": "nope"}},
        {"playback": {"cycle_effects": ["nope"]}},
        {"params": {"fire": {"speed": 4}}},
        {"params": {"fire": {"speed": True}}},
        {"params": {"fire": {"size": 1}}},
        {"params": {"slice": {"color": "red"}}},
    ],
)
def test_invalid_patch(patch: Any) -> None:
    with pytest.raises(SettingsError):
        apply_patch(Settings(), patch)


def test_broken_file_is_set_aside(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text("{oops")
    assert Store(tmp_path).load_settings() == Settings()
    assert (tmp_path / "settings.json.broken").read_text() == "{oops"


def test_unknown_items_are_dropped(tmp_path: Path) -> None:
    raw = {
        "future": 1,
        "wled": {"host": "tree", "extra": 1},
        "playback": {"effect": "gone", "cycle_effects": ["gone", "fire"]},
        "params": {"gone": {"speed": 1}, "fire": {"speed": 2, "old": 1}, "snow": {"speed": 99}},
    }
    (tmp_path / "settings.json").write_text(json.dumps(raw))
    settings = Store(tmp_path).load_settings()
    assert settings.wled.host == "tree"
    assert settings.playback.effect == "rainbow_spin"
    assert settings.playback.cycle_effects == ["fire"]
    assert settings.params["fire"] == {"speed": 2}
    assert settings.params["snow"] == {"speed": 1}

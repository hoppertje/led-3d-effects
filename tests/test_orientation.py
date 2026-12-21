"""The map may be rotated while loading, but never mirrored."""

import json
import re
from pathlib import Path

import numpy as np
import pytest

import led_3d_effects
from led_3d_effects.ledmap import LedMap

MANIFEST = Path(__file__).parent.parent / "custom_components/led_3d_effects/manifest.json"
POINTS = np.random.default_rng(0).uniform(-1, 1, (30, 3))
CSV = "index,x,y,z\n" + "\n".join(f"{i},{x},{y},{z}" for i, (x, y, z) in enumerate(POINTS))


@pytest.mark.parametrize("up", ["x", "y", "z"])
@pytest.mark.parametrize("flip", [False, True])
def test_not_mirrored(up: str, flip: bool) -> None:
    led_map = LedMap.from_csv_text(CSV, up=up, flip=flip)
    # The linear part of the transformation from scan to map has a positive determinant
    source = np.column_stack([POINTS, np.ones(len(POINTS))])
    linear = np.linalg.lstsq(source, led_map.xyz, rcond=None)[0][:3]
    assert np.linalg.det(linear) > 0


def test_versions_are_equal() -> None:
    root = Path(__file__).resolve().parent.parent / "addon" / "led-3d-effects"
    config = re.search(r'^version: "(.+)"', (root / "config.yaml").read_text("utf-8"), re.M)
    manifest = json.loads((MANIFEST).read_text("utf-8"))
    changelog = re.search(r"^## (\S+)", (root / "CHANGELOG.md").read_text("utf-8"), re.M)
    assert config and changelog
    assert config[1] == changelog[1] == led_3d_effects.__version__ == manifest["version"]

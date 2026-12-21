"""Generate sample_tree.csv: a made-up tree in the format of a MariMapper 3D scan.

Usage: python tools/make_sample_tree.py
A string of LEDs winds up a cone, evenly spread over it. Some LEDs are left out on purpose,
as in a real scan, because the add-on estimates their positions.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

TARGET = Path(__file__).resolve().parent.parent / "sample_tree.csv"
LEDS, MISSING = 500, 25
HEIGHT, RADIUS, TURNS = 16.0, 5.0, 13


def rows() -> list[str]:
    rng = np.random.default_rng(1)
    # The square root keeps the distance between LEDs equal from bottom to top
    t = 1 - np.sqrt(1 - np.linspace(0, 0.998, LEDS))
    angle = t * TURNS * 2 * math.pi
    radius = RADIUS * (1 - t) + rng.normal(0, 0.12, LEDS)
    x, z = radius * np.cos(angle), radius * np.sin(angle)
    y = HEIGHT * t + rng.normal(0, 0.12, LEDS)  # up, as in most scans
    slope = math.hypot(HEIGHT, RADIUS)
    out, up = HEIGHT / slope, RADIUS / slope
    normals = np.column_stack([out * np.cos(angle), np.full(LEDS, up), out * np.sin(angle)])
    error = rng.uniform(0.05, 0.4, LEDS)
    # Keep the first and the last LED, so that the length of the string is known
    missing = set(rng.choice(np.arange(1, LEDS - 1), MISSING, replace=False).tolist())
    return [
        ",".join([str(i), *(f"{v:.6f}" for v in (x[i], y[i], z[i], *normals[i], error[i]))])
        for i in range(LEDS)
        if i not in missing
    ]


if __name__ == "__main__":
    lines = ["index,x,y,z,xn,yn,zn,error", *rows()]
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{TARGET.name}: {len(lines) - 1} of {LEDS} LEDs")

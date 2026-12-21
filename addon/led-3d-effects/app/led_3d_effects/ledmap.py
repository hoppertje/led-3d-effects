"""Loading and normalising a MariMapper 3D export (index,x,y,z,...).

Coordinates after loading: z is the height, 0 (bottom) to 1 (top); x and y are centred on
the trunk with radius 1; r and angle are cylindrical coordinates around the trunk.
"""

import math
from pathlib import Path
from typing import Self

import numpy as np
from numpy.typing import NDArray

MAX_LEDS = 5000
MIN_LEDS = 4
MAX_COORDINATE = 1e9

FloatArray = NDArray[np.float64]


class MapError(ValueError):
    """The map cannot be used; the message is meant for the user."""


def _parse_rows(text: str) -> tuple[NDArray[np.int64], FloatArray]:
    lines = text.removeprefix("\ufeff").splitlines()
    header = [c.strip().lower() for c in lines[0].split(",")] if lines else []
    if header[:4] != ["index", "x", "y", "z"]:
        raise MapError(
            "This is not a MariMapper 3D export: the first line must start with index,x,y,z."
        )
    indices: list[int] = []
    points: list[list[float]] = []
    for number, line in enumerate(lines[1:], start=2):
        if not line.strip(" \t,"):
            continue
        parts = line.split(",")
        try:
            index = int(parts[0])
            point = [float(v) for v in parts[1:4]]
        except ValueError:
            raise MapError(f"Line {number} contains a value that is not a number.") from None
        if len(point) < 3:
            raise MapError(f"Line {number} has too few columns.")
        if not all(abs(v) <= MAX_COORDINATE for v in point):  # also False for NaN
            raise MapError(f"Line {number} contains an invalid coordinate.")
        if index < 0:
            raise MapError(f"Line {number} has a negative LED index.")
        if index >= MAX_LEDS:
            raise MapError(f"Line {number}: LED index {index} is too high (max {MAX_LEDS - 1}).")
        indices.append(index)
        points.append(point)
    if not indices:
        raise MapError("There are no LEDs in this file.")
    return np.array(indices, dtype=np.int64), np.array(points, dtype=np.float64)


class LedMap:
    x: FloatArray
    y: FloatArray
    z: FloatArray
    r: FloatArray
    angle: FloatArray

    def __init__(self, xyz: FloatArray, known: NDArray[np.bool_], up: str = "z") -> None:
        self.count = len(xyz)
        self.known = known  # True where MariMapper found the LED
        self.up = up
        self.aspect = 1.0  # real height / real radius
        self._set_coords(xyz)
        self.normalise()

    def _set_coords(self, xyz: FloatArray) -> None:
        self.xyz = xyz
        self.x, self.y, self.z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
        self.r = np.hypot(self.x, self.y)
        self.angle = np.arctan2(self.y, self.x)  # -pi..pi

    def normalise(self) -> None:
        xyz = self.xyz.copy()
        zmin, zmax = np.percentile(xyz[:, 2], [1, 99])
        height = max(float(zmax - zmin), 1e-9)
        xyz[:, 2] = (xyz[:, 2] - zmin) / height
        xyz[:, :2] -= np.median(xyz[:, :2], axis=0)
        radius = max(float(np.percentile(np.hypot(xyz[:, 0], xyz[:, 1]), 99)), 1e-9)
        xyz[:, :2] /= radius
        # The limits only matter for degenerate maps (all LEDs on a line or in a plane)
        self.aspect = min(max(height / radius, 0.05), 50.0)
        self._set_coords(xyz)

    @classmethod
    def from_csv_text(
        cls, text: str, led_count: int | None = None, up: str = "auto", flip: bool = False
    ) -> Self:
        idx, pts = _parse_rows(text)
        n = led_count or int(idx.max()) + 1
        if n > MAX_LEDS:
            raise MapError(f"The LED count can be at most {MAX_LEDS}.")

        # Pick the vertical axis: a tree is taller than it is wide
        up_axis = int(np.argmax(np.ptp(pts, axis=0))) if up == "auto" else "xyz".index(up)
        # Cyclic order and a half turn: both are rotations, so the tree is never mirrored
        pts = pts[:, [(up_axis + 1) % 3, (up_axis + 2) % 3, up_axis]]
        if flip:
            pts[:, 1:] *= -1

        xyz = np.full((n, 3), np.nan)
        known = np.zeros(n, dtype=np.bool_)
        keep = idx < n
        xyz[idx[keep]] = pts[keep]
        known[idx[keep]] = True
        found = int(known.sum())
        if found == 0:
            raise MapError(f"None of the LEDs in the map are within the first {n} LEDs.")
        if found < MIN_LEDS:
            raise MapError(f"The map needs at least {MIN_LEDS} LEDs, but only {found} can be used.")

        # LEDs MariMapper couldn't see: interpolate along the string from their nearest found
        # neighbours (they're physically between them).
        if found < n:
            ids = np.arange(n)
            for a in range(3):
                xyz[:, a] = np.interp(ids, ids[known], xyz[known, a])
        return cls(xyz, known, "xyz"[up_axis])

    @classmethod
    def from_marimapper(
        cls,
        path: str | Path,
        led_count: int | None = None,
        up: str = "auto",
        flip: bool = False,
    ) -> Self:
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise MapError("The file is not a text file (UTF-8).") from None
        return cls.from_csv_text(text, led_count, up, flip)

    @classmethod
    def demo_tree(cls, n: int = 500, turns: float = 12) -> Self:
        """A spiral of LEDs around a cone, for testing without a scan."""
        t = np.linspace(0, 1, n)
        rng = np.random.default_rng(1)
        radius = (1 - t) * 0.45 + rng.normal(0, 0.03, n)
        a = t * turns * 2 * math.pi
        xyz = np.column_stack(
            [radius * np.cos(a), radius * np.sin(a), t * 1.6 + rng.normal(0, 0.02, n)]
        )
        return cls(xyz, np.ones(n, dtype=np.bool_))

"""The effects. Each is f(map, t, state, params) -> (count, 3) array of RGB in 0..1.

For music effects, state["sound"] is the current Sound.

`t` is the effect's own time in seconds: it already includes the speed setting. `state` is a
dict that the effect may use to remember things between frames.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from .audio import BANDS, Sound
from .ledmap import FloatArray, LedMap

State = dict[str, Any]
Params = dict[str, Any]
EffectFn = Callable[[LedMap, float, State, Params], FloatArray]


@dataclass(frozen=True)
class Effect:
    name: str
    fn: EffectFn
    label: str
    description: str
    params: list[dict[str, Any]]
    music: bool = False  # follows the music by itself


EFFECTS: dict[str, Effect] = {}


def range_param(
    key: str, label: str, low: float, high: float, step: float, default: float
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "range",
        "min": low,
        "max": high,
        "step": step,
        "default": default,
    }


def color_param(key: str, label: str, default: str) -> dict[str, Any]:
    return {"key": key, "label": label, "type": "color", "default": default}


SPEED = range_param("speed", "Speed", 0, 3, 0.05, 1)


def effect(
    name: str,
    label: str,
    description: str,
    params: Sequence[dict[str, Any]] = (SPEED,),
    music: bool = False,
) -> Callable[[EffectFn], EffectFn]:
    def wrap(fn: EffectFn) -> EffectFn:
        EFFECTS[name] = Effect(name, fn, label, description, list(params), music)
        return fn

    return wrap


def default_params(name: str) -> Params:
    return {p["key"]: p["default"] for p in EFFECTS[name].params}


# --- Colour helpers (all vectorised; values 0..1) ---


def hsv(h: ArrayLike, s: ArrayLike, v: ArrayLike) -> FloatArray:
    """Vectorised HSV -> RGB. h is an array; s and v are arrays or scalars in 0..1."""
    h = np.mod(np.asarray(h, dtype=np.float64), 1.0)
    s = np.broadcast_to(np.asarray(s, dtype=np.float64), h.shape)
    v = np.broadcast_to(np.asarray(v, dtype=np.float64), h.shape)
    i = np.floor(h * 6).astype(int) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    choices = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)]
    out = np.zeros((*h.shape, 3))
    for k, rgb in enumerate(choices):
        out[i == k] = np.stack(rgb, -1)[i == k]
    return out


def glow(dist: FloatArray, width: float) -> FloatArray:
    """1 at dist=0, fading smoothly to 0 at |dist| >= width."""
    out: FloatArray = np.clip(1 - np.abs(dist) / width, 0, 1) ** 2
    return out


def palette(stops: ArrayLike, t: FloatArray) -> FloatArray:
    """Interpolate a list of RGB stops (0..1) at positions t (0..1)."""
    colours = np.asarray(stops, dtype=np.float64)
    pos = np.clip(t, 0, 1) * (len(colours) - 1)
    lo = np.floor(pos).astype(int)
    hi = np.minimum(lo + 1, len(colours) - 1)
    f = (pos - lo)[..., None]
    out: FloatArray = colours[lo] * (1 - f) + colours[hi] * f
    return out


def hex_rgb(colour: str) -> FloatArray:
    colour = colour.lstrip("#")
    return np.array([int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4)])


# --- Effects ---


@effect(
    "rainbow_spin", "Rainbow spin", "Rainbow wrapped around the trunk, rotating and drifting up"
)
def rainbow_spin(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    return hsv(m.angle / (2 * math.pi) + m.z * 0.5 - t * 0.15, 1.0, 1.0)


@effect(
    "rising_plane",
    "Rising plane",
    "A glowing horizontal slice moving up the tree, new colour each pass",
)
def rising_plane(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    period = 3.0
    level = (t / period) % 1.0 * 1.4 - 0.2
    hue = math.floor(t / period) * 0.17
    return hsv(np.full(m.count, hue), 0.9, glow(m.z - level, 0.18))


@effect(
    "tilted_sweep", "Tilted sweep", "A plane at a slowly turning tilt sweeping through the tree"
)
def tilted_sweep(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    a = t * 0.4
    d = m.x * math.cos(a) * 0.7 + m.y * math.sin(a) * 0.7 + (m.z - 0.5) * 2 * 0.7
    v = glow(d - math.sin(t * 0.9) * 1.4, 0.3)
    return hsv(0.55 + d * 0.15, 0.8, v) + 0.03


@effect(
    "sphere_pulse",
    "Sphere pulse",
    "Coloured shells expanding outward from a point that wanders inside the tree",
)
def sphere_pulse(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    cx, cy = 0.3 * math.sin(t * 0.7), 0.3 * math.cos(t * 0.5)
    cz = 0.5 + 0.25 * math.sin(t * 0.3)
    d = np.sqrt((m.x - cx) ** 2 + (m.y - cy) ** 2 + ((m.z - cz) * 2) ** 2)
    wave = (d * 2.5 - t * 1.2) % 1.0
    return hsv(d * 0.3 + t * 0.05, 1.0, glow(wave - 0.5, 0.25))


@effect("spiral", "Spiral", "Two coloured stripes spiralling up around the tree")
def spiral(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    a = (m.angle / (2 * math.pi) + m.z * 2.0 - t * 0.4) % 1.0
    red = glow(a - 0.25, 0.12)
    green = glow(a - 0.75, 0.12)
    out: FloatArray = (
        np.stack([red, red * 0.1, red * 0.1], -1)
        + np.stack([green * 0.1, green, green * 0.2], -1)
        + 0.04
    )
    return out


@effect("snow", "Snow", "Snowflakes falling down the tree on a dim blue background")
def snow(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    if "flakes" not in s:
        rng = np.random.default_rng()
        k = 40
        s["rng"] = rng
        s["flakes"] = np.column_stack(  # x, y, z, speed
            [
                rng.uniform(-0.8, 0.8, k),
                rng.uniform(-0.8, 0.8, k),
                rng.uniform(0, 1.2, k),
                rng.uniform(0.15, 0.35, k),
            ]
        )
        s["last"] = t
    rng, f = s["rng"], s["flakes"]
    f[:, 2] -= f[:, 3] * (t - s["last"])
    s["last"] = t
    reset = f[:, 2] < -0.1
    f[reset, 2] = 1.15
    f[reset, 0:2] = rng.uniform(-0.8, 0.8, (int(reset.sum()), 2))
    d = np.sqrt(
        (m.x[:, None] - f[:, 0]) ** 2
        + (m.y[:, None] - f[:, 1]) ** 2
        + ((m.z[:, None] - f[:, 2]) * 2) ** 2
    )
    v = glow(d, 0.4).max(axis=1)
    out: FloatArray = np.array([0.0, 0.02, 0.08]) + v[:, None] * np.array([0.9, 0.95, 1.0])
    return out


@effect("fire", "Fire", "Flames rising from the bottom, flickering")
def fire(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    # Cheap 3D flicker: sum of moving sines (no noise library needed)
    n = (
        np.sin(m.x * 5 + t * 3.1)
        + np.sin(m.y * 6 - t * 2.3)
        + np.sin(m.z * 9 - t * 6.0)
        + np.sin((m.x + m.y) * 4 + m.z * 7 - t * 4.7)
    )
    stops = [(0, 0, 0), (0.5, 0.02, 0), (1, 0.25, 0), (1, 0.6, 0.05), (1, 0.9, 0.5)]
    return palette(stops, 1.15 - m.z * 1.3 + n * 0.12)


@effect("twinkle", "Twinkle", "Warm white base with random sparkles that fade out")
def twinkle(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    if "level" not in s:
        s.update(rng=np.random.default_rng(), level=np.zeros(m.count), last=t)
    level = s["level"]
    dt = max(t - s["last"], 0)
    s["last"] = t
    level *= math.exp(-dt * 3)
    level[s["rng"].random(m.count) < dt * 0.6] = 1.0
    base = np.array([1.0, 0.55, 0.2]) * 0.15
    out: FloatArray = base + level[:, None] * np.array([1.0, 0.9, 0.8])
    return out


@effect(
    "solid",
    "Solid colour",
    "The whole tree in one colour",
    [color_param("color", "Colour", "#ff9933")],
)
def solid(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    return np.tile(hex_rgb(p["color"]), (m.count, 1))


@effect(
    "gradient",
    "Gradient",
    "Two colours flowing into each other up the tree",
    [
        SPEED,
        color_param("color", "First colour", "#ff2a00"),
        color_param("color2", "Second colour", "#3300ff"),
    ],
)
def gradient(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    mix = 0.5 - 0.5 * np.cos((m.z - t * 0.1) * 2 * math.pi)
    return palette([hex_rgb(p["color"]), hex_rgb(p["color2"])], mix)


@effect(
    "candy_cane",
    "Candy cane",
    "Stripes winding around the tree like a candy cane",
    [
        SPEED,
        color_param("color", "First colour", "#ff0000"),
        color_param("color2", "Second colour", "#ffffff"),
    ],
)
def candy_cane(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    wave = np.sin(m.angle + (m.z * 3 - t * 0.3) * 2 * math.pi)
    # Steep but not hard edges, so that LEDs fade instead of flicker
    return palette([hex_rgb(p["color"]), hex_rgb(p["color2"])], 0.5 + wave * 3)


@effect(
    "comet",
    "Comet",
    "A comet with a glowing tail circling up the tree",
    [SPEED, color_param("color", "Colour", "#66aaff")],
)
def comet(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    # The head and the points of its tail, on a spiral that narrows towards the top
    age = np.linspace(0, 1, 24)
    height = (t * 0.2) % 1.5 - age * 0.25
    angle = height * 4 * 2 * math.pi
    radius = np.clip(1 - height, 0, 1) * 0.8
    d = np.sqrt(
        (m.x[:, None] - radius * np.cos(angle)) ** 2
        + (m.y[:, None] - radius * np.sin(angle)) ** 2
        + ((m.z[:, None] - height) * 2) ** 2
    )
    light = glow(d, 0.35) * (1 - age) ** 1.5
    core = glow(d[:, 0], 0.3)
    out: FloatArray = light.max(axis=1)[:, None] * hex_rgb(p["color"]) + core[:, None] * 0.6
    return out


@effect(
    "lighthouse",
    "Lighthouse",
    "Two beams of light turning around the trunk",
    [SPEED, color_param("color", "Colour", "#ffd080")],
)
def lighthouse(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    # Distance to the nearest of two opposite beams, in half turns (-0.5..0.5)
    d = (m.angle / math.pi - t * 0.5 + 0.5) % 1.0 - 0.5
    out: FloatArray = (glow(d, 0.3)[:, None] + 0.03) * hex_rgb(p["color"])
    return out


@effect("fill_up", "Fill up", "The tree fills with colour from the bottom, then empties again")
def fill_up(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    period = 8.0
    phase = (t / period) % 1.0
    level = (1 - abs(phase * 2 - 1)) * 1.2 - 0.1
    hue = math.floor(t / period) * 0.23 + m.z * 0.15
    body = np.clip((level - m.z) / 0.06, 0, 1) * 0.6
    return hsv(hue, 0.95, body) + glow(m.z - level, 0.06)[:, None] * 0.7


@effect("waves", "Waves", "A sea rolling through the tree, with foam on the crests")
def waves(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    surface = (
        0.5
        + 0.12 * np.sin(m.x * 3 + t * 1.6)
        + 0.08 * np.sin(m.y * 4 - t * 1.1)
        + 0.1 * math.sin(t * 0.35)
    )
    depth = surface - m.z
    sea = palette([(0, 0.55, 0.6), (0, 0.15, 0.6), (0, 0.02, 0.2)], depth * 1.8)
    foam = glow(depth, 0.07)
    out: FloatArray = sea * (depth > 0)[:, None] + foam[:, None] * np.array([0.6, 0.9, 0.9])
    return out


@effect("plasma", "Plasma", "Slow clouds of colour drifting through the whole tree")
def plasma(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    n = (
        np.sin(m.x * 2.5 + t * 0.7)
        + np.sin(m.y * 2.1 - t * 0.5)
        + np.sin(m.z * 5.0 + t * 0.4)
        + np.sin(np.sqrt(m.x**2 + m.y**2 + (m.z * 2 - 1) ** 2) * 3 - t * 0.9)
    )
    return hsv(n * 0.18 + t * 0.03, 0.9, 0.65 + 0.35 * np.sin(n * 2))


@effect("aurora", "Aurora", "Northern lights: green and purple curtains waving in the dark")
def aurora(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    fold = m.angle * 2 + np.sin(m.z * 4 + t * 0.6) * 0.8
    curtain = np.sin(fold + t * 0.35) * 0.5 + np.sin(m.angle * 3 - t * 0.5) * 0.5
    v = np.clip(0.35 + curtain, 0, 1) ** 1.5 * (0.35 + 0.65 * np.clip(m.z * 1.4, 0, 1))
    colours = [(0, 0.5, 0.25), (0.05, 1, 0.35), (0.1, 0.7, 0.6), (0.6, 0.1, 0.9)]
    out: FloatArray = palette(colours, m.z + 0.15 * np.sin(t * 0.4)) * v[:, None]
    return out


@effect("fireworks", "Fireworks", "Rockets climbing the trunk and bursting in the tree")
def fireworks(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    rng = s.setdefault("rng", np.random.default_rng())
    rockets = s.setdefault("rockets", [])  # (start time, x, y, burst height, hue)
    if t >= s.get("next", t):
        rockets.append((t, *rng.uniform(-0.4, 0.4, 2), rng.uniform(0.35, 0.9), rng.random()))
        s["next"] = t + rng.uniform(0.6, 1.6)
    climb, burn = 0.7, 1.4
    s["rockets"] = rockets = [r for r in rockets if t - r[0] < climb + burn]
    out: FloatArray = np.zeros((m.count, 3))
    for start, x, y, z, hue in rockets:
        age = t - start
        if age < climb:  # a spark on its way up
            at = (age / climb, x * age / climb, y * age / climb)
            d = np.sqrt((m.x - at[1]) ** 2 + (m.y - at[2]) ** 2 + ((m.z - z * at[0]) * 2) ** 2)
            out += glow(d, 0.25)[:, None] * np.array([1.0, 0.7, 0.3])
            continue
        left = 1 - (age - climb) / burn
        d = np.sqrt((m.x - x) ** 2 + (m.y - y) ** 2 + ((m.z - z) * 2) ** 2)
        shell = glow(d - (1 - left**2) * 1.1, 0.35) * left
        flash = glow(d, 0.6) * max(left - 0.8, 0) * 5
        out += hsv(hue + d * 0.1, 0.85, shell) + flash[:, None]
    return out


@effect(
    "ornaments", "Ornaments", "Every LED a bauble in red, green, gold or blue, softly breathing"
)
def ornaments(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    if "colour" not in s:
        rng = np.random.default_rng(7)  # the same baubles every time
        colours = np.array([(1, 0.05, 0.05), (0.05, 0.8, 0.1), (1, 0.55, 0.05), (0.1, 0.25, 1)])
        s["colour"] = colours[rng.integers(0, len(colours), m.count)]
        s["phase"] = rng.uniform(0, 2 * math.pi, m.count)
        s["rate"] = rng.uniform(0.6, 1.6, m.count)
    v = 0.55 + 0.45 * np.sin(s["phase"] + s["rate"] * t)
    out: FloatArray = s["colour"] * v[:, None]
    return out


@effect(
    "spectrum",
    "Music: spectrum",
    "The tones of the music around the tree, from bass to treble. Needs a WLED that sends sound",
    [],
    music=True,
)
def spectrum(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    sound: Sound = s.get("sound") or Sound()
    # From bass to treble and back around the trunk, so that there is no seam
    place = np.abs(m.angle) / math.pi * (BANDS - 1)
    height = np.interp(place, np.arange(BANDS), sound.bands)
    lit = np.clip((height * 1.1 - m.z) / 0.1, 0, 1)
    tip = glow(m.z - height * 1.1, 0.07) * np.clip(height * 5, 0, 1)
    return hsv(place / BANDS * 0.8, 1.0, lit * 0.8 + 0.02) + tip[:, None] * 0.6


@effect(
    "bass_pulse",
    "Music: bass pulse",
    "Rings of light leaving the trunk with every beat. Needs a WLED that sends sound",
    [color_param("color", "Colour", "#ff2266"), color_param("color2", "Ring colour", "#33aaff")],
    music=True,
)
def bass_pulse(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    sound: Sound = s.get("sound") or Sound()
    rings = s.setdefault("rings", [])  # start times
    if sound.beats != s.setdefault("beats", sound.beats):
        s["beats"] = sound.beats
        rings.append(t)
    s["rings"] = rings = [start for start in rings if t - start < 1.2]
    d = np.sqrt(m.r**2 + ((m.z - 0.35) * 2) ** 2)
    core = np.clip(1.2 - d / (0.3 + sound.bass * 1.3), 0, 1) * (0.05 + 0.95 * sound.bass)
    out: FloatArray = core[:, None] * hex_rgb(p["color"]) + 0.01
    for start in rings:
        age = (t - start) / 1.2
        out += (glow(d - age * 2.2, 0.3) * (1 - age))[:, None] * hex_rgb(p["color2"])
    return out


@effect(
    "level_meter",
    "Music: level meter",
    "The louder the music, the higher the light. Needs a WLED that sends sound",
    [],
    music=True,
)
def level_meter(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    sound: Sound = s.get("sound") or Sound()
    dt = max(t - s.get("last", t), 0.0)
    s["last"] = t
    top = s["top"] = max(sound.level, s.get("top", 0.0) - dt * 0.35)  # falls slowly
    lit = np.clip((sound.level - m.z) / 0.05, 0, 1)
    hue = np.clip(0.36 - m.z * 0.4, 0, 1)  # green, yellow, red
    marker = glow(m.z - top, 0.05) * min(top * 10, 1)
    return hsv(hue, 1.0, lit * 0.8 + 0.02) + marker[:, None]


@effect(
    "slice",
    "Slice",
    "A line of light at a height, thickness and colour that you choose",
    [
        range_param("height", "Height", 0, 1, 0.005, 0.5),
        range_param("width", "Thickness", 0.01, 0.3, 0.005, 0.06),
        color_param("color", "Colour", "#ffffff"),
    ],
)
def slice_(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    v = glow(m.z - p["height"], max(p["width"], 0.005))
    out: FloatArray = v[:, None] * hex_rgb(p["color"])
    return out


@effect(
    "height_test",
    "Height test",
    "Bottom red to top blue, static; use it to check your map's orientation",
    [],
)
def height_test(m: LedMap, t: float, s: State, p: Params) -> FloatArray:
    return hsv(m.z * 0.66, 1.0, 1.0)

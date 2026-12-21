"""One-shot effects that play once over the running effect, such as a flash or a rocket.

Each is f(map, age, state, colour) -> Layer. `age` is the time in seconds since the start.
`state` is a dict of this run only, with a random generator in "rng". `colour` is the main colour
that was asked for, or None for the trigger's own colours. play() fades every layer to nothing at
the end, so the running effect returns without a jump.

Photosensitivity: the tree may never flash more than 3 times per second. That holds within a
trigger, and `gap` spaces the starts when many are asked for at once.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from .effects import State, glow, hsv, palette
from .ledmap import FloatArray, LedMap

END_FADE = 0.35


@dataclass(frozen=True)
class Layer:
    light: FloatArray  # (count, 3), RGB in 0..1
    cover: FloatArray  # (count,), how much of the running effect is hidden, 0..1


TriggerFn = Callable[[LedMap, float, State, FloatArray | None], Layer]


@dataclass(frozen=True)
class Trigger:
    name: str
    fn: TriggerFn
    label: str
    description: str
    duration: float
    gap: float  # shortest time in seconds until the next trigger starts


TRIGGERS: dict[str, Trigger] = {}


def trigger(
    name: str, label: str, description: str, duration: float, gap: float = 0.35
) -> Callable[[TriggerFn], TriggerFn]:
    def wrap(fn: TriggerFn) -> TriggerFn:
        TRIGGERS[name] = Trigger(name, fn, label, description, duration, gap)
        return fn

    return wrap


def trigger_list() -> list[dict[str, Any]]:
    return [
        {"name": t.name, "label": t.label, "description": t.description, "duration": t.duration}
        for t in TRIGGERS.values()
    ]


def play(name: str, m: LedMap, age: float, state: State, colour: FloatArray | None) -> Layer:
    item = TRIGGERS[name]
    state.setdefault("rng", np.random.default_rng())
    layer = item.fn(m, age, state, colour)
    if layer.light.shape != (m.count, 3) or layer.cover.shape != (m.count,):
        raise ValueError(f"wrong layer shape {layer.light.shape}, {layer.cover.shape}")
    fade = _ease((item.duration - age) / END_FADE)
    return Layer(np.clip(layer.light, 0, 1) * fade, np.clip(layer.cover, 0, 1) * fade)


def overlay(base: FloatArray, layers: Sequence[Layer]) -> FloatArray:
    """Lay the triggers over a frame. The brightest one wins, so they never dim each other."""
    if not layers:
        return base
    cover = np.max([layer.cover for layer in layers], axis=0)
    light = np.max([layer.light for layer in layers], axis=0)
    out: FloatArray = base * (1 - cover)[:, None] + light
    return out


# --- Helpers ---


def _ease(v: float) -> float:
    """0 below 0, 1 above 1, and smooth in between."""
    v = min(max(v, 0.0), 1.0)
    return v * v * (3 - 2 * v)


def _dim(m: LedMap, age: float, amount: float) -> FloatArray:
    """Darken the running effect, so that sparks stand out against it."""
    return np.full(m.count, amount * _ease(age / 0.25))


def _distance(
    m: LedMap, x: ArrayLike, y: ArrayLike, z: ArrayLike, sideways: float = 1.0
) -> FloatArray:
    """Distance of every LED to every point: (count, points). The tree is 2 high, radius 1."""
    px, py, pz = (np.atleast_1d(np.asarray(v, dtype=np.float64)) for v in (x, y, z))
    flat = (m.x[:, None] - px) ** 2 + (m.y[:, None] - py) ** 2
    out: FloatArray = np.sqrt(flat * sideways**2 + ((m.z[:, None] - pz) * 2) ** 2)
    return out


def _specks(light: FloatArray, colours: FloatArray) -> FloatArray:
    """Each LED takes the light (count, points) and the colour of its brightest point."""
    best = light.argmax(axis=1)
    out: FloatArray = light[np.arange(len(light)), best][:, None] * colours[best]
    return out


def _colours(rng: np.random.Generator, count: int, colour: FloatArray | None) -> FloatArray:
    if colour is not None:
        return np.tile(colour, (count, 1))
    return hsv(rng.random(count), 0.85, 1.0)


def _or(colour: FloatArray | None, default: tuple[float, float, float]) -> FloatArray:
    return np.array(default) if colour is None else colour


# --- Triggers ---


@trigger("flash", "Flash", "The whole tree lights up once and fades away", 1.6)
def flash(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    """One flash per run. No trigger flashes faster than 3 times per second."""
    v = _ease(age / 0.12) * (1 - _ease((age - 0.12) / 1.48))
    return Layer(np.tile(_or(colour, (1.0, 0.95, 0.85)) * v, (m.count, 1)), np.full(m.count, v))


@trigger("rocket", "Rocket", "A rocket climbs the trunk and bursts in the top", 2.8)
def rocket(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    climb, top, sparks = 1.0, 0.82, 48
    if "speed" not in s:
        rng = s["rng"]
        s["hue"], s["turn"] = rng.random(), rng.uniform(0, 2 * math.pi)
        out = rng.normal(size=(sparks, 3))
        out /= np.linalg.norm(out, axis=1)[:, None]
        s["speed"] = out * rng.uniform(0.6, 1.25, (sparks, 1))
        s["life"] = rng.uniform(1.0, 1.75, sparks)
    main = hsv(np.array(s["hue"]), 0.85, 1.0) if colour is None else colour
    light = np.zeros((m.count, 3))

    if age < climb + 0.35:
        # The head and its tail: where the rocket was during the last moments
        back = np.linspace(0, 1, 16)
        then = age - back * 0.35
        phase = np.clip(then / climb, 0, 1)
        height = top * phase**1.4
        wobble = 0.1 * (1 - phase)
        angle = s["turn"] + phase * 9
        # Counts sideways less, as the LEDs at the bottom are far from the trunk
        d = _distance(m, wobble * np.cos(angle), wobble * np.sin(angle), height, 0.4)
        lit = ((then >= 0) & (then < climb)) * (1 - back) ** 1.3
        heat = palette([(1, 0.95, 0.8), (1, 0.6, 0.15), (0.8, 0.12, 0)], back)
        light = _specks(glow(d, 0.42) * lit, heat)

    if age >= climb:
        burn = age - climb
        reach = (1 - math.exp(-3.2 * burn)) * 1.05
        at = s["speed"] * reach
        d = _distance(m, at[:, 0], at[:, 1], top + at[:, 2] / 2 - 0.17 * burn**2)
        left = np.clip(1 - burn / s["life"], 0, 1) ** 0.8 * _ease(burn / 0.08)
        shine = np.clip(glow(d, 0.5) * 2.2, 0, 1) * left
        light = np.maximum(light, _specks(shine, np.tile(main, (sparks, 1))))
        # The bang itself, brightest in the middle
        bang = _ease(burn / 0.08) * (1 - _ease((burn - 0.08) / 0.7))
        core = glow(_distance(m, 0, 0, top)[:, 0], 1.7) * bang
        light = np.maximum(light, core[:, None] * (0.6 + 0.4 * main))
    return Layer(light, _dim(m, age, 0.8))


@trigger("shockwave", "Shockwave", "A sphere of light expanding from the middle of the tree", 1.6)
def shockwave(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    d = _distance(m, 0, 0, 0.5)[:, 0]
    gone = age / 1.6
    front = 2.1 * (1 - (1 - gone) ** 1.25)
    behind = front - d
    ring = glow(behind, 0.3)
    wake = np.where(behind > 0, np.exp(-np.maximum(behind, 0) * 3), 0) * 0.5
    v = np.maximum(ring, wake) * _ease(age / 0.1)
    light = v[:, None] * _or(colour, (0.2, 0.6, 1.0)) + (ring**2 * _ease(age / 0.1))[:, None] * 0.5
    return Layer(light, np.clip(v * 1.5, 0, 1))


@trigger("lightning", "Lightning", "A jagged bolt strikes from top to bottom", 1.5, gap=1.0)
def lightning(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    if "x" not in s:
        rng = s["rng"]
        corners = 11
        turns = rng.choice([-1, 1], corners) * rng.uniform(0.15, 0.5, corners)
        angle = rng.uniform(0, 2 * math.pi) + np.cumsum(turns)
        height = np.linspace(1.05, -0.05, corners)
        radius = np.clip(1.05 - height, 0.05, 1) * 0.8
        fine = np.linspace(0, corners - 1, 44)
        s["x"] = np.interp(fine, range(corners), radius * np.cos(angle))
        s["y"] = np.interp(fine, range(corners), radius * np.sin(angle))
        s["z"] = np.interp(fine, range(corners), height)
    # One strike and one softer afterglow, 0.55 s apart
    strike = math.exp(-max(age - 0.15, 0) * 7)
    after = 0.55 * _ease((age - 0.5) / 0.1) * math.exp(-max(age - 0.65, 0) * 4)
    reached = np.clip((1.1 - age / 0.13 * 1.2 - s["z"]) / -0.1, 0, 1)
    d = _distance(m, s["x"], s["y"], s["z"])
    bolt = (np.clip(glow(d, 0.42) * 2, 0, 1) * reached).max(axis=1) * max(strike, after)
    sky = 0.22 * _ease(age / 0.12) * max(strike, after)
    main = _or(colour, (0.55, 0.7, 1.0))
    light = (bolt[:, None] + sky) * main + (bolt**2)[:, None] * 0.6
    return Layer(light, _dim(m, age, 0.85))


@trigger("confetti", "Confetti", "Coloured specks raining down through the tree", 3.4)
def confetti(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    count = 70
    if "x" not in s:
        rng = s["rng"]
        angle, radius = rng.uniform(0, 2 * math.pi, count), np.sqrt(rng.random(count))
        s["x"], s["y"] = radius * np.cos(angle), radius * np.sin(angle)
        s["delay"] = rng.uniform(0, 1.4, count)
        s["fall"] = rng.uniform(0.6, 0.95, count)
        s["phase"] = rng.uniform(0, 2 * math.pi, count)
        s["colour"] = _colours(rng, count, colour)
    height = 1.15 - np.maximum(age - s["delay"], 0) * s["fall"]
    sway = 0.12 * np.sin(age * 4 + s["phase"])
    d = _distance(m, s["x"] + sway, s["y"] + sway, height)
    light = _specks(np.clip(glow(d, 0.36) * 1.4, 0, 1) * (age > s["delay"]), s["colour"])
    return Layer(light, _dim(m, age, 0.75))


@trigger("sparkle_burst", "Sparkle burst", "Sparkles spreading from the middle, then fading", 2.4)
def sparkle_burst(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    if "start" not in s:
        rng = s["rng"]
        spread = _distance(m, 0, 0, 0.5)[:, 0] * 0.35
        s["start"] = spread + np.minimum(rng.exponential(0.3, m.count), 1.0)
        s["peak"] = np.where(rng.random(m.count) < 0.65, rng.uniform(0.5, 1, m.count), 0)
        s["white"] = rng.random((m.count, 1)) * 0.6
    # Every LED sparkles once
    own = age - s["start"]
    v = np.clip(own / 0.08, 0, 1) * np.exp(-np.maximum(own - 0.08, 0) * 3.5) * s["peak"]
    main = _or(colour, (1.0, 0.7, 0.25))
    return Layer(v[:, None] * (main + (1 - main) * s["white"]), _dim(m, age, 0.75))


@trigger("wipe", "Wipe", "A bright plane sweeping from the bottom to the top", 1.6)
def wipe(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    level = -0.2 + 1.8 * _ease(age / 1.6)
    below = level - m.z
    plane = glow(below, 0.12)
    tail = np.where(below > 0, np.exp(-np.maximum(below, 0) * 7), 0) * 0.7
    v = np.maximum(plane, tail)
    light = v[:, None] * _or(colour, (0.2, 1.0, 0.6)) + (plane**2)[:, None] * 0.5
    return Layer(light, np.clip(v * 1.4, 0, 1))


@trigger("doorbell", "Doorbell", "Two gentle warm pulses, as a notification", 2.6)
def doorbell(m: LedMap, age: float, s: State, colour: FloatArray | None) -> Layer:
    pulse = math.sin(math.pi * min(age / 1.3, 2.0)) ** 2
    shape = pulse * (0.75 + 0.25 * np.clip(m.z, 0, 1))
    return Layer(shape[:, None] * _or(colour, (1.0, 0.6, 0.2)), np.full(m.count, pulse * 0.9))

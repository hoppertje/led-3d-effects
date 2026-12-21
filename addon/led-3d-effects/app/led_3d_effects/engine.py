"""The render thread: computes frames, streams them to WLED and keeps the last one for viewers."""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .audio import Receiver, Sound
from .ddp import DDPSender, to_bytes
from .effects import EFFECTS, hex_rgb
from .ledmap import FloatArray, LedMap
from .store import Settings
from .triggers import TRIGGERS, Layer, overlay, play

log = logging.getLogger(__name__)

RETRY_SECONDS = 5.0
IDENTIFY_SECONDS = 10.0
MAX_TRIGGERS = 8
CONNECT_SECONDS = 2.0  # longest that a trigger waits for the connection to WLED
MAX_STEP = 0.5  # longest step in effect time, so nothing jumps after a pause

Target = tuple[str, int]


@dataclass(frozen=True)
class Frame:
    seq: int
    map_id: str
    data: bytes


@dataclass(eq=False)
class _Run:
    """A trigger that is playing. Only the render thread uses it after it is added."""

    name: str
    colour: FloatArray | None
    asked: float
    started: float | None = None
    state: dict[str, Any] = field(default_factory=dict)


class _Output:
    """The connection to WLED, used by the render thread.

    Host names are resolved in a helper thread (_connect), as that can take seconds."""

    def __init__(self) -> None:
        self.error: str | None = None
        self.streaming = False
        self._target: Target | None = None
        self._sender: DDPSender | None = None
        self._attempt: list[DDPSender | Exception] | None = None  # filled by the helper thread
        self._lock = threading.Lock()
        self._retry_at = 0.0
        self._logged: Target | None = None  # logged once, not for every trigger or switch

    def pending(self, target: Target) -> bool:
        """Whether the connection is still being made: not ready, and not failed either."""
        return target != self._target or (self._sender is None and self.error is None)

    def close(self) -> None:
        with self._lock:
            if self._attempt and isinstance(self._attempt[0], DDPSender):
                self._attempt[0].close()
            self._attempt = None  # a running helper sees this and closes its own socket
        if self._sender:
            self._sender.close()
        self._sender = None
        self._target = None
        self._retry_at = 0.0
        self.error = None
        self.streaming = False

    def _connect(self, target: Target, attempt: list[DDPSender | Exception]) -> None:
        result: DDPSender | Exception
        try:
            result = DDPSender(*target)
        except (OSError, UnicodeError) as err:
            result = err
        with self._lock:
            if self._attempt is attempt:
                attempt.append(result)
            elif isinstance(result, DDPSender):
                result.close()

    def _fail(self, text: str) -> None:
        if text != self.error:
            log.warning("%s", text)
            self._logged = None  # tell when it works again
        self.error = text
        self.streaming = False
        self._retry_at = time.monotonic() + RETRY_SECONDS

    def send(self, target: Target, data: bytes) -> None:
        if target != self._target:
            self.close()
            self._target = target
        if self._sender is None:
            self._poll_connection(target)
        if self._sender is None:
            return
        try:
            self._sender.send(data)
        except OSError as err:
            self._sender.close()
            self._sender = None
            self._fail(f"Cannot send to WLED at {target[0]}: {err.strerror or err}")
            return
        if target != self._logged:
            log.info("Streaming to WLED at %s:%d", *target)
            self._logged = target
        self.streaming = True
        self.error = None

    def _poll_connection(self, target: Target) -> None:
        with self._lock:
            attempt = self._attempt
            if attempt:
                self._attempt = None
        if attempt:
            result = attempt[0]
            if isinstance(result, Exception):
                self._fail(f"Cannot find WLED at '{target[0]}'. Check the address.")
            else:
                self._sender = result
        elif attempt is None and time.monotonic() >= self._retry_at:
            new: list[DDPSender | Exception] = []
            self._attempt = new
            threading.Thread(target=self._connect, args=(target, new), daemon=True).start()


def _approach(value: float, target: float, step: float) -> float:
    return min(value + step, target) if value < target else max(value - step, target)


class Engine:
    def __init__(self, settings: Settings) -> None:
        self._cond = threading.Condition()
        # Guarded by _cond
        self._settings = settings
        self._map: LedMap | None = None
        self._map_id = ""
        self._viewers = 0
        self._identify: tuple[int, float] | None = None
        self._triggers: list[_Run] = []  # oldest first
        self._next_trigger = 0.0  # earliest start of the next one
        self._stopping = False
        self._frame: Frame | None = None
        self._effect = settings.playback.effect
        self._effect_since = time.monotonic()
        self._states: dict[str, dict[str, Any]] = {}
        # Used by the render thread
        self._times: dict[str, float] = {}
        self._failed: set[str] = set()
        self._fps = 0.0
        self._weights: dict[str, float] = {}  # effects being shown; more than one: crossfading
        self._colours: dict[tuple[str, str], FloatArray] = {}  # colours on their way to a new one
        self._fade = 0.0  # 0 = off, 1 = on, in between while switching
        self._brightness = 0.0
        self.receiver = Receiver()
        self._sound = Sound()
        self._output = _Output()
        self._thread = threading.Thread(target=self._run, name="render", daemon=True)

    # --- Called by the server ---

    def start(self) -> None:
        self.receiver.start()
        self._thread.start()

    def stop(self) -> None:
        self.receiver.stop()
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def update(self, settings: Settings, led_map: LedMap | None, map_id: str) -> None:
        with self._cond:
            old, new = self._settings.playback, settings.playback
            self._settings = settings
            if (old.effect, old.cycle) != (new.effect, new.cycle):
                self._effect = new.effect
                self._effect_since = time.monotonic()
            if led_map is not self._map:
                self._map, self._map_id = led_map, map_id
                self._frame = None
                self._identify = None
                self._triggers = []
                self._states = {}
                self._weights = {}
            self._cond.notify_all()

    def add_viewer(self) -> None:
        with self._cond:
            self._viewers += 1
            self._cond.notify_all()

    def remove_viewer(self) -> None:
        with self._cond:
            self._viewers -= 1

    @property
    def viewers(self) -> int:
        return self._viewers

    def identify(self, index: int | None) -> None:
        with self._cond:
            until = time.monotonic() + IDENTIFY_SECONDS
            self._identify = None if index is None else (index, until)

    def trigger(self, name: str, colour: FloatArray | None = None) -> bool:
        """Play a trigger once over the running effect. False if there is no map."""
        with self._cond:
            if self._map is None:
                return False
            self._triggers.append(_Run(name, colour, time.monotonic()))
            del self._triggers[:-MAX_TRIGGERS]
            self._cond.notify_all()
        return True

    def frame(self) -> Frame | None:
        with self._cond:
            return self._frame

    def status(self) -> dict[str, Any]:
        source = self.receiver.source()
        with self._cond:
            return {
                "effect": self._effect,
                "streaming": self._output.streaming,
                "fps": round(self._fps, 1),
                "error": self._output.error,
                "identify": self._current_identify(),
                "trigger": self._triggers[-1].name if self._triggers else None,
                "music": {"source": source, "playing": bool(source and self._sound.playing > 0.5)},
            }

    # --- Render thread ---

    def _current_identify(self) -> int | None:
        if self._identify and time.monotonic() >= self._identify[1]:
            self._identify = None
        return self._identify[0] if self._identify else None

    def _wants_output(self) -> bool:
        return self._settings.output.enabled and bool(self._settings.wled.host)

    def _fading_out(self) -> bool:
        return self._fade > 0 and bool(self._settings.wled.host)

    def _active(self) -> bool:
        lit = self._wants_output() or self._fading_out()
        shown = lit or self._viewers > 0 or bool(self._triggers)
        return self._map is not None and shown

    def _run(self) -> None:
        last = next_at = window_start = time.monotonic()
        window_frames = 0
        while True:
            with self._cond:
                if not self._active() and not self._stopping:
                    self._output.close()
                    self._fps = self._fade = 0.0
                    self._cond.wait_for(lambda: self._active() or self._stopping)
                    last = next_at = window_start = time.monotonic()
                    window_frames = 0
                if self._stopping:
                    break
            now = time.monotonic()
            try:
                self._tick(now, min(now - last, MAX_STEP))
            except Exception:
                self._log_once("frame", "Cannot make a frame")
            last = now
            window_frames += 1
            if now - window_start >= 1:
                self._fps = window_frames / (now - window_start)
                window_start, window_frames = now, 0
            # Keep the rhythm, but don't try to catch up after a long frame
            next_at = max(next_at + 1 / self._settings.output.fps, time.monotonic() - 0.1)
            time.sleep(max(0.0, next_at - time.monotonic()))
        self._output.close()

    def _log_once(self, key: str, message: str) -> None:
        if key not in self._failed:
            self._failed.add(key)
            log.exception("%s", message)

    def _advance_triggers(self, now: float) -> list[tuple[_Run, float]]:
        """The triggers to draw now, with their age. Drops those that are finished."""
        wled = self._settings.wled
        # With the output off, the connection is made for the trigger: don't miss its start
        wait = (
            not self._settings.output.enabled
            and bool(wled.host)
            and self._output.pending((wled.host, wled.port))
        )
        playing = []
        for run in list(self._triggers):
            if run.started is None:
                if wait and now - run.asked < CONNECT_SECONDS:
                    continue
                if now < self._next_trigger and not self._settings.output.fast_flashes:
                    continue  # it starts a little later, so that the tree never strobes
                run.started = now
                gap = 0.0 if self._settings.output.fast_flashes else TRIGGERS[run.name].gap
                self._next_trigger = now + gap
            duration = TRIGGERS[run.name].duration
            age = max(now - run.started, 0.0)
            if age >= duration:
                self._triggers.remove(run)  # after this last frame, equal to the effect below
            playing.append((run, min(age, duration)))
        return playing

    def _advance_cycle(self, now: float) -> None:
        playback = self._settings.playback
        names = playback.cycle_effects
        if not playback.cycle or not names or now - self._effect_since < playback.duration:
            return
        position = names.index(self._effect) + 1 if self._effect in names else 0
        self._effect = names[position % len(names)]
        self._effect_since = now

    def _tick(self, now: float, dt: float) -> None:
        with self._cond:
            settings, led_map, map_id = self._settings, self._map, self._map_id
            if led_map is None:
                return
            wants_output, viewers = self._wants_output(), self._viewers
            wants_output = wants_output or self._fading_out()  # up to and including black
            # With the output off, WLED gets only the triggers, over black
            only_triggers = bool(self._triggers and settings.wled.host) and not wants_output
            paused = bool(self._triggers) and not (wants_output or viewers)  # nobody sees it
            playing = self._advance_triggers(now)
            if not paused:
                self._advance_cycle(now)
            name = self._effect
            identify = self._current_identify()
            transition = settings.playback.transition
            step = dt / transition if transition else 1.0

        fast = settings.output.fast_flashes
        self._sound.update(self.receiver.take(), settings.music.sensitivity, dt, fast)
        layers = self._render_triggers(playing, led_map)
        rgb = effect = black = np.zeros((led_map.count, 3))
        if not paused:
            effect = self._render_mix(name, led_map, settings, dt, step)
            if identify is None:
                rgb = overlay(effect, layers)
        if identify is not None:
            rgb = np.zeros((led_map.count, 3))
            rgb[identify] = 1.0

        if viewers:
            data = to_bytes(rgb)
            with self._cond:
                if self._map is led_map:
                    seq = self._frame.seq + 1 if self._frame else 1
                    self._frame = Frame(seq, map_id, data)
        output = settings.output
        if self._fade == 0:
            self._brightness = output.brightness
        self._brightness = _approach(self._brightness, output.brightness, step)
        self._fade = _approach(self._fade, float(self._wants_output()), step)
        if wants_output or only_triggers:
            if only_triggers and identify is None:
                rgb = overlay(black, layers)
            elif identify is None and self._fade < 1:
                rgb = overlay(effect * self._fade, layers)
            self._output.send(
                (settings.wled.host, settings.wled.port),
                to_bytes(rgb, self._brightness, output.gamma),
            )
        else:
            self._output.close()

    def _render_mix(
        self, name: str, led_map: LedMap, settings: Settings, dt: float, step: float
    ) -> FloatArray:
        """The current effect, while it takes over from the ones before it."""
        old = self._weights
        weight = _approach(old.get(name, 0.0), 1.0, step) if old else 1.0
        others = sum(w for n, w in old.items() if n != name)
        scale = (1 - weight) / others if others else 0.0
        self._weights = {n: w * scale for n, w in old.items() if n != name and w * scale > 0.002}
        self._weights[name] = weight
        out: FloatArray = np.zeros((led_map.count, 3))
        for effect, share in self._weights.items():
            params = self._smooth_colours(effect, settings.params[effect], step, effect in old)
            sound, react = self._sound, 0.0
            if settings.music.react and not EFFECTS[effect].music:
                react = sound.playing  # normal again when the music stops
            pace = 1 + react * (sound.level * 2 - 0.4)
            t = self._times.get(effect, 0.0) + dt * params.get("speed", 1) * pace
            self._times[effect] = t
            state = self._states.setdefault(effect, {})
            state["sound"] = sound
            rgb = self._render(effect, led_map, t, state, params)
            share *= 1 - react * (0.95 if settings.output.fast_flashes else 0.7) * (
                1 - max(sound.level, sound.bass, sound.beat)
            )
            out += np.clip(np.nan_to_num(rgb), 0, 1) * share
        return out

    def _smooth_colours(
        self, effect: str, params: dict[str, Any], step: float, visible: bool
    ) -> dict[str, Any]:
        """Let a changed colour of a visible effect fade to the new one."""
        out = dict(params)
        for key, value in params.items():
            if not isinstance(value, str):
                continue
            target = hex_rgb(value)
            colour = self._colours.get((effect, key), target) if visible else target
            colour = colour + np.clip(target - colour, -step, step)
            self._colours[effect, key] = colour
            if not np.array_equal(colour, target):
                out[key] = "#" + "".join(f"{round(c * 255):02x}" for c in colour.tolist())
        return out

    def _render_triggers(self, playing: list[tuple[_Run, float]], led_map: LedMap) -> list[Layer]:
        layers = []
        for run, age in playing:
            try:
                layers.append(play(run.name, led_map, age, run.state, run.colour))
            except Exception:
                self._log_once(f"trigger {run.name}", f"Trigger {run.name} failed")
                with self._cond:
                    if run in self._triggers:
                        self._triggers.remove(run)
        return layers

    def _render(
        self, name: str, led_map: LedMap, t: float, state: dict[str, Any], params: dict[str, Any]
    ) -> FloatArray:
        try:
            rgb = EFFECTS[name].fn(led_map, t, state, params)
            if rgb.shape != (led_map.count, 3):
                raise ValueError(f"wrong frame shape {rgb.shape}")
            return rgb
        except Exception:
            self._log_once(name, f"Effect {name} failed")
            return np.zeros((led_map.count, 3))

import socket
import time
from typing import Any

import numpy as np
import pytest

from led_3d_effects.audio import Packet, Receiver, Sound, parse
from led_3d_effects.effects import EFFECTS, default_params
from led_3d_effects.engine import Engine
from led_3d_effects.ledmap import LedMap
from led_3d_effects.store import Settings, apply_patch
from tools.fake_audio import packet

TREE = LedMap.demo_tree(200)
# As sent by a real WLED 0.15.1 in a quiet room, with some rumble in the lowest bands
REAL = b"00002\0" + bytes(12) + bytes([30, 19]) + bytes(20) + bytes.fromhex("0000803f")


def test_parse() -> None:
    quiet = parse(REAL)
    assert quiet
    assert (quiet.volume, quiet.peak) == (0, False)
    np.testing.assert_allclose(quiet.bands[:3], [30 / 255, 19 / 255, 0])
    beat = parse(packet(0.0, 120))
    assert beat and beat.peak
    assert beat.volume == pytest.approx(230 / 255)
    for bad in (b"", REAL[:-1], b"00001\0" + REAL[6:], REAL[:12] + b"\0\0\xc0\x7f" + REAL[16:]):
        assert parse(bad) is None


def test_receiver_keeps_to_one_source() -> None:
    receiver = Receiver()
    assert receiver.take() is None
    assert receiver.source() is None
    receiver.feed(packet(0.0, 120), "a")
    receiver.feed(REAL, "b")  # ignored while a is sending
    receiver.feed(packet(0.2, 120), "a")
    first, second = receiver.take(), receiver.take()
    assert first and first.peak  # the peak came with an earlier packet
    assert second and not second.peak
    assert receiver.source() == "a"


def test_sound_never_strobes_and_ends() -> None:
    sound = Sound()
    loud = Packet(0.9, True, np.full(16, 0.9))
    for _ in range(100):
        sound.update(loud, 1, 0.02)  # a peak in every packet for 2 s
    assert sound.beats <= 6
    assert sound.level > 0.8
    assert sound.playing == 1
    for _ in range(400):
        sound.update(None, 1, 0.02)
    assert max(sound.level, sound.bass, sound.beat, sound.playing) < 0.01


def test_fast_flashes_follow_every_beat() -> None:
    sound = Sound()
    loud, quiet = Packet(0.9, True, np.full(16, 0.9)), Packet(0, False, np.zeros(16))
    lows = []
    for step in range(240):  # 8 beats per second
        sound.update(loud if step % 6 == 0 else quiet, 1, 0.02, True)
        lows.append(max(sound.level, sound.bass, sound.beat))
    assert sound.beats == 40
    assert min(lows[100:]) < 0.35 < 0.6 < max(lows[100:])


def test_a_bump_is_not_music() -> None:
    sound = Sound()
    loud, quiet = Packet(0.9, True, np.full(16, 0.9)), Packet(0, False, np.zeros(16))
    for step in range(500):  # a bump of 0.3 s every 2.5 s
        sound.update(loud if step % 125 < 15 else quiet, 1, 0.02)
        assert sound.playing == 0
    for step in range(200):  # short beats with gaps
        sound.update(loud if step % 25 < 12 else quiet, 1, 0.02)
    assert sound.playing == 1


def frame(name: str, sound: Sound, seconds: float = 0) -> Any:
    state: dict[str, Any] = {"sound": sound}
    EFFECTS[name].fn(TREE, 0, state, default_params(name))
    sound.beats += 1
    return np.clip(EFFECTS[name].fn(TREE, seconds, state, default_params(name)), 0, 1)


@pytest.mark.parametrize("name", [n for n, e in EFFECTS.items() if e.music])
def test_music_effects(name: str) -> None:
    loud = Sound(level=0.8, bass=0.8, bands=np.full(16, 0.8), beat=1)
    assert frame(name, loud, 0.1).mean() > frame(name, Sound(), 5).mean() + 0.1


def test_engine_follows_real_packets(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("L3D_AUDIO_PORT", str(port))
    patch = {
        "music": {"react": True},
        "playback": {"effect": "solid", "transition": 0},
        "params": {"solid": {"color": "#ffffff"}},
    }
    settings = apply_patch(Settings(), patch)
    engine = Engine(settings)
    engine.update(settings, TREE, "a")
    engine.add_viewer()
    engine.start()

    def level() -> int:
        current = engine.frame()
        return current.data[0] if current else 0

    try:
        time.sleep(0.2)
        assert level() == 255  # without music, an effect looks as always
        assert engine.status()["music"] == {"source": None, "playing": False}
        seen = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            start = time.monotonic()
            while (t := time.monotonic() - start) < 3.2:
                sender.sendto(packet(t, 100), ("127.0.0.1", port))
                time.sleep(0.02)
                if t > 2.2:
                    seen.append(level())
        assert engine.status()["music"] == {"source": "127.0.0.1", "playing": True}
        assert max(seen) > 230
        assert min(seen) < 200
    finally:
        engine.stop()

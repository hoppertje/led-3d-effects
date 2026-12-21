import dataclasses
import socket
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from led_3d_effects import engine as engine_module
from led_3d_effects.effects import EFFECTS
from led_3d_effects.engine import Engine
from led_3d_effects.ledmap import LedMap
from led_3d_effects.store import Settings, apply_patch


@pytest.fixture
def engine() -> Iterator[Engine]:
    running = Engine(Settings())
    running.start()
    yield running
    running.stop()


def wait_for(check: Callable[[], object]) -> None:
    deadline = time.monotonic() + 3
    while not check():
        assert time.monotonic() < deadline, "timeout"
        time.sleep(0.01)


def test_sends_udp_and_identify(engine: Engine) -> None:
    tree = LedMap.demo_tree(50)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(3)
        settings = apply_patch(
            Settings(),
            {
                "wled": {"host": "127.0.0.1", "port": receiver.getsockname()[1]},
                "output": {"enabled": True, "brightness": 0.5},
            },
        )
        engine.update(settings, tree, "a")
        assert len(receiver.recv(2000)) == 10 + 150
        wait_for(lambda: engine.status()["streaming"])
        engine.identify(7)
        expected = bytes(21) + bytes([128] * 3) + bytes(126)
        wait_for(lambda: receiver.recv(2000)[10:] == expected)
        assert engine.status()["identify"] == 7
        engine.update(Settings(), tree, "a")
        wait_for(lambda: not engine.status()["streaming"])


def test_unknown_host_keeps_rendering(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    class NoSuchHost:
        def __init__(self, *_: object) -> None:
            raise socket.gaierror("no such host")

    monkeypatch.setattr(engine_module, "DDPSender", NoSuchHost)
    settings = apply_patch(Settings(), {"wled": {"host": "nope"}, "output": {"enabled": True}})
    engine.update(settings, LedMap.demo_tree(50), "a")
    engine.add_viewer()
    wait_for(lambda: engine.status()["error"] and engine.frame())
    frame = engine.frame()
    assert frame
    wait_for(lambda: (new := engine.frame()) and new.seq > frame.seq)


def test_sleeps_without_viewers_and_survives_broken_effect(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setitem(EFFECTS, "fire", dataclasses.replace(EFFECTS["fire"], fn=broken))
    engine.update(Settings(), LedMap.demo_tree(50), "a")
    time.sleep(0.1)
    assert engine.frame() is None
    engine.add_viewer()
    wait_for(engine.frame)
    settings = apply_patch(Settings(), {"playback": {"effect": "fire"}})
    engine.update(settings, LedMap.demo_tree(20), "b")
    wait_for(lambda: (f := engine.frame()) and f.map_id == "b" and f.data == bytes(60))
    engine.update(Settings(), LedMap.demo_tree(20), "c")
    wait_for(lambda: (f := engine.frame()) and any(f.data))


def test_cycle() -> None:
    engine = Engine(Settings())
    patch = {"playback": {"cycle": True, "duration": 3, "cycle_effects": ["fire", "snow"]}}
    engine.update(apply_patch(Settings(), patch), LedMap.demo_tree(20), "a")
    shown = []
    now = time.monotonic()
    for step in (0, 4, 5, 8, 12):
        engine._tick(now + step, 0.02)
        shown.append(engine.status()["effect"])
    assert shown == ["rainbow_spin", "fire", "fire", "snow", "fire"]

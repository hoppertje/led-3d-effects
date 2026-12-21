import asyncio
import dataclasses
import socket
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from led_3d_effects import engine as engine_module
from led_3d_effects.effects import hex_rgb
from led_3d_effects.engine import MAX_TRIGGERS, Engine
from led_3d_effects.ledmap import LedMap
from led_3d_effects.server import create_app
from led_3d_effects.store import Settings, apply_patch
from led_3d_effects.triggers import TRIGGERS, overlay, play

TREE = LedMap.demo_tree(60)


def wait_for(check: Callable[[], object]) -> None:
    deadline = time.monotonic() + 3
    while not check():
        assert time.monotonic() < deadline, "timeout"
        time.sleep(0.01)


@pytest.mark.parametrize("name", TRIGGERS)
@pytest.mark.parametrize("colour", [None, "#ff0000"])
@pytest.mark.parametrize("seed", range(5))
def test_every_trigger(name: str, colour: str | None, seed: int) -> None:
    rgb = None if colour is None else hex_rgb(colour)
    state: dict[str, Any] = {"rng": np.random.default_rng(seed)}
    base = np.full((TREE.count, 3), 0.3)
    changed, levels = 0.0, []
    for age in np.linspace(0, TRIGGERS[name].duration, 100):
        layer = play(name, TREE, float(age), state, rgb)
        out = overlay(base, [layer])
        assert out.shape == (TREE.count, 3)
        assert np.isfinite(out).all()
        changed = max(changed, float(np.abs(out - base).max()))
        levels.append(float(layer.light.mean()))
    assert changed > 0.3
    np.testing.assert_array_equal(out, base)
    # The whole tree gets bright at most twice: no strobing
    flashes, dark = 0, True
    for level in levels:
        if dark and level > max(levels) * 0.5:
            flashes, dark = flashes + 1, False
        elif level < max(levels) * 0.3:  # it really went darker in between
            dark = True
    assert flashes <= 2


def test_overlay_leaves_the_effect_undisturbed() -> None:
    engines = [Engine(Settings()), Engine(Settings())]
    now = time.monotonic()
    for engine in engines:
        engine.update(Settings(), TREE, "a")
        engine.add_viewer()
    assert engines[0].trigger("flash")
    differs = []
    for step in range(30):
        for engine in engines:
            engine._tick(now + 0.1 * step, 0.1)
        frames = [engine.frame() for engine in engines]
        assert frames[0] and frames[1]
        differs.append(frames[0].data != frames[1].data)
        if step == 1:
            assert engines[0].status()["trigger"] == "flash"
    assert any(differs[:10])
    assert not any(differs[17:])
    assert engines[0].status()["trigger"] is None


def test_streams_over_black_while_output_is_off() -> None:
    engine = Engine(Settings())
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(3)
        port = receiver.getsockname()[1]
        settings = apply_patch(Settings(), {"wled": {"host": "127.0.0.1", "port": port}})
        engine.update(settings, TREE, "a")
        engine.start()
        try:
            engine.trigger("flash", hex_rgb("#ff0000"))
            frames = [receiver.recv(2000)[10:]]
            while engine.status()["trigger"]:
                frames.append(receiver.recv(2000)[10:])
            wait_for(lambda: not engine.status()["streaming"])
            receiver.settimeout(0.15)
            with pytest.raises(TimeoutError):
                while True:
                    frames.append(receiver.recv(2000)[10:])
            pixels = np.frombuffer(b"".join(frames), np.uint8).reshape(-1, TREE.count, 3)
            assert pixels[..., 0].max() > 140  # brightness 0.6
            assert not pixels[..., 1:].any()  # nothing of the rainbow
            assert not pixels[-1].any()
            assert engine._times == {}  # the effect stood still
        finally:
            engine.stop()


def test_waits_for_the_connection_but_not_for_long(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module._Output, "_connect", lambda *_: None)
    engine = Engine(Settings())
    engine.update(apply_patch(Settings(), {"wled": {"host": "slow"}}), TREE, "a")
    engine.trigger("flash")
    now = time.monotonic()
    engine._tick(now + 1.5, 0.02)
    assert engine._triggers[0].started is None
    engine._tick(now + 2.1, 0.02)
    assert engine._triggers[0].started is not None
    engine._tick(now + 4, 0.02)
    assert engine.status()["trigger"] is None
    engine.stop()


def test_never_strobes() -> None:
    engine = Engine(Settings())
    engine.update(Settings(), TREE, "a")
    now = time.monotonic()
    for name in ("flash", "flash", "lightning", "flash"):
        engine.trigger(name)
    runs = list(engine._triggers)
    for step in range(100):
        engine._tick(now + step * 0.02, 0.02)
    starts = [run.started for run in runs]
    assert None not in starts
    gaps = np.diff(np.array(starts, dtype=float))
    assert (gaps >= [0.35, 0.35, 1.0]).all()
    assert (gaps <= [0.4, 0.4, 1.05]).all()  # delayed, not dropped


def test_fast_flashes_start_at_once() -> None:
    settings = apply_patch(Settings(), {"output": {"fast_flashes": True}})
    engine = Engine(settings)
    engine.update(settings, TREE, "a")
    for name in ("lightning", "flash", "flash"):
        engine.trigger(name)
    now = time.monotonic()
    engine._tick(now, 0.02)
    assert [run.started for run in engine._triggers] == [now] * 3


def test_cap_map_change_identify_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = Engine(Settings())
    assert not engine.trigger("flash")
    engine.update(Settings(), TREE, "a")
    engine.add_viewer()
    engine.trigger("doorbell")
    for _ in range(MAX_TRIGGERS):
        engine.trigger("rocket")
    assert [run.name for run in engine._triggers] == ["rocket"] * MAX_TRIGGERS

    now = time.monotonic()
    engine._tick(now, 0.02)
    engine.identify(2)
    engine._tick(now + 0.5, 0.02)
    frame = engine.frame()
    assert frame and frame.data == bytes(6) + b"\xff" * 3 + bytes(TREE.count * 3 - 9)

    engine.update(Settings(), None, "")
    assert engine.status()["trigger"] is None

    def broken(*_: object) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setitem(TRIGGERS, "flash", dataclasses.replace(TRIGGERS["flash"], fn=broken))
    engine.update(Settings(), TREE, "b")
    engine.trigger("flash")
    engine._tick(now + 1, 0.02)
    assert engine.status()["trigger"] is None
    assert (frame := engine.frame()) and any(frame.data)


def test_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("L3D_ALLOW_ANY_CLIENT", "1")
    sample = (Path(__file__).parent.parent / "sample_tree.csv").read_bytes()

    async def main() -> None:
        async with TestClient(TestServer(create_app(tmp_path))) as client:

            async def trigger(body: Any) -> tuple[int, Any]:
                async with client.post("/api/trigger", json=body) as reply:
                    return reply.status, await reply.json()

            status, body = await trigger({"name": "rocket"})
            assert (status, body["error"]) == (404, "no_map")
            state = await (await client.post("/api/map", data=sample)).json()
            assert [t["name"] for t in state["triggers"]] == list(TRIGGERS)
            assert set(state["triggers"][0]) == {"name", "label", "description", "duration"}
            assert state["status"]["trigger"] is None

            duration = TRIGGERS["rocket"].duration
            answer = (200, {"name": "rocket", "duration": duration})
            assert await trigger({"name": "rocket"}) == answer
            assert await trigger({"name": "rocket", "color": "#00ff00"}) == answer
            state = await (await client.get("/api/state")).json()
            assert state["status"]["trigger"] == "rocket"
            for bad in ({"name": "nope"}, {}, [], {"name": []}):
                status, body = await trigger(bad)
                assert (status, body["error"]) == (400, "unknown_trigger")
            for color in ("red", 5, "#12345", "#123456\n"):
                status, body = await trigger({"name": "flash", "color": color})
                assert (status, body["error"]) == (400, "invalid_color")
            state = await (await client.delete("/api/map")).json()
            assert state["status"]["trigger"] is None

    asyncio.run(main())

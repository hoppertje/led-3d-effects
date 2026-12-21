import asyncio
import json
import logging
import socket
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from led_3d_effects.engine import Engine
from led_3d_effects.ledmap import LedMap
from led_3d_effects.server import create_app
from led_3d_effects.store import Settings, Store, apply_patch

TREE = LedMap.demo_tree(60)


def look(effect: str, color: str = "#ffffff", **playback: Any) -> dict[str, Any]:
    return {"playback": {"effect": effect, **playback}, "params": {"solid": {"color": color}}}


def test_presets_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("L3D_ALLOW_ANY_CLIENT", "1")

    async def main() -> None:
        async with TestClient(TestServer(create_app(tmp_path))) as client:

            async def call(method: str, path: str, status: int = 200, **kw: Any) -> Any:
                async with client.request(method, path, **kw) as reply:
                    body = await reply.json()
                    assert reply.status == status, body
                    return body

            async def patch(body: Any) -> Any:
                return await call("PATCH", "/api/settings", json=body)

            await patch({**look("solid", "#ff0000"), "output": {"brightness": 0.3}})
            state = await call("POST", "/api/presets", json={"name": "  Calm   evening "})
            assert state["status"]["preset"] == "Calm evening"
            state = await patch({"output": {"brightness": 0.9}})
            assert state["status"]["preset"] is None

            cycle = {"cycle": True, "duration": 7, "cycle_effects": ["fire", "snow"]}
            await patch({"playback": cycle, "params": {"fire": {"speed": 2}}})
            await call("POST", "/api/presets", json={"name": "Party"})
            state = await call("POST", "/api/presets/apply", json={"name": "calm evening"})
            assert state["status"]["preset"] == "Calm evening"
            assert state["settings"]["output"] == {
                "enabled": False,  # a preset doesn't switch the tree
                "brightness": 0.3,
                "gamma": 2.2,
                "fps": 40,
                "fast_flashes": False,
            }
            await patch({"params": {"fire": {"speed": 1}}, "playback": {"duration": 30}})
            state = await call("POST", "/api/presets/apply", json={"name": "Party"})
            assert state["settings"]["playback"].items() >= cycle.items()
            assert state["settings"]["params"]["fire"]["speed"] == 2

            # The same name replaces
            state = await call("POST", "/api/presets", json={"name": "CALM evening"})
            assert [p["name"] for p in state["settings"]["presets"]] == ["CALM evening", "Party"]
            for bad in ({"name": " "}, {"name": 5}, {"name": "x" * 41}, []):
                error = await call("POST", "/api/presets", 400, json=bad)
                assert error["error"] == "invalid_name"
            await call("POST", "/api/presets/apply", 404, json={"name": "nope"})
            await call("DELETE", "/api/presets?name=nope", 404)
            state = await call("DELETE", "/api/presets?name=Party")
            assert [p["name"] for p in state["settings"]["presets"]] == ["CALM evening"]

    asyncio.run(main())
    # Kept after a restart; a preset that this version doesn't understand is dropped alone
    path = tmp_path / "settings.json"
    raw = json.loads(path.read_text("utf-8"))
    raw["presets"].append({"name": "Future", "brightness": 1, "effect": "hologram"})
    path.write_text(json.dumps(raw), "utf-8")
    assert [p.name for p in Store(tmp_path).load_settings().presets] == ["CALM evening"]


class Watched:
    """An engine with a viewer, ticked by hand."""

    def __init__(self, patch: dict[str, Any]) -> None:
        self.settings = apply_patch(Settings(), patch)
        self.engine = Engine(self.settings)
        self.engine.update(self.settings, TREE, "a")
        self.engine.add_viewer()
        self.now = time.monotonic()

    def change(self, patch: dict[str, Any]) -> None:
        self.settings = apply_patch(self.settings, patch)
        self.engine.update(self.settings, TREE, "a")

    def colour(self, dt: float) -> list[int]:
        self.now += dt
        self.engine._tick(self.now, dt)
        frame = self.engine.frame()
        assert frame
        return list(frame.data[:3])


def test_colour_and_effect_fade() -> None:
    show = Watched(look("solid", "#ff0000", transition=1))
    assert show.colour(0.1) == [255, 0, 0]  # nothing to fade from
    show.change(look("solid", "#0000ff"))
    red, _, blue = show.colour(0.5)
    assert 120 <= red <= 135
    assert 120 <= blue <= 135
    assert show.colour(0.5) == [0, 0, 255]

    # solid (blue) to slice, which is dark at LED 0 at the bottom
    show.change(look("slice", "#0000ff"))
    assert 120 <= show.colour(0.5)[2] <= 135
    # Changing back halfway doesn't jump
    show.change(look("solid", "#0000ff"))
    assert 145 <= show.colour(0.1)[2] <= 160
    assert show.colour(0.5) == [0, 0, 255]
    assert list(show.engine._weights) == ["solid"]

    show.change(look("solid", "#00ff00", transition=0))
    assert show.colour(0.02) == [0, 255, 0]


def test_on_off_fades_and_logs_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        wled = {"host": "127.0.0.1", "port": receiver.getsockname()[1]}
        base = {"wled": wled, **look("solid", transition=0.4)}
        output: dict[str, Any] = {"enabled": True, "brightness": 1, "gamma": 1}
        on = apply_patch(Settings(), {**base, "output": output})
        off = apply_patch(on, {"output": {"enabled": False}})
        engine = Engine(on)
        engine.update(on, TREE, "a")
        engine.start()

        def levels(until: int) -> np.ndarray[Any, Any]:
            out = [receiver.recv(2000)[10]]
            while out[-1] != until:
                out.append(receiver.recv(2000)[10])
            return np.array(out, dtype=int)

        try:
            for _ in range(2):
                rising = levels(255)
                assert (np.diff(rising) >= 0).all()
                assert len(rising) >= 8
                engine.update(off, TREE, "a")
                falling = levels(0)
                assert (np.diff(falling) <= 0).all()
                assert len(falling) >= 8
                receiver.settimeout(0.2)
                rest = []
                with pytest.raises(TimeoutError):  # and then it stops
                    while len(rest) < 5:
                        rest.append(receiver.recv(2000)[10:])
                assert not any(b"".join(rest))
                receiver.settimeout(2)
                engine.trigger("flash")
                assert levels(0).size  # starts dark; the rest of the flash is read below
                deadline = time.monotonic() + 3
                while engine.status()["trigger"] or engine.status()["streaming"]:
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
                receiver.setblocking(False)
                with pytest.raises(BlockingIOError):
                    while True:
                        receiver.recv(2000)
                receiver.settimeout(2)
                engine.update(on, TREE, "a")
        finally:
            engine.stop()
    assert sum("Streaming" in r.message for r in caplog.records) == 1

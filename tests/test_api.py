import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from led_3d_effects.server import API, create_app

SAMPLE = (Path(__file__).parent.parent / "sample_tree.csv").read_bytes()
Client = TestClient[web.Request, web.Application]


@pytest.fixture(autouse=True)
def allow_any(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("L3D_ALLOW_ANY_CLIENT", "1")


def run(data_dir: Path, scenario: Callable[[Client], Awaitable[None]]) -> None:
    async def main() -> None:
        async with TestClient(TestServer(create_app(data_dir))) as client:
            await scenario(client)

    asyncio.run(main())


async def call(client: Client, method: str, path: str, status: int = 200, **kw: Any) -> Any:
    async with client.request(method, path, **kw) as reply:
        body = await reply.json()
        assert reply.status == status, body
        return body


def test_map_and_settings(tmp_path: Path) -> None:
    async def first(c: Client) -> None:
        assert (await call(c, "GET", "/api/state"))["map"] is None
        assert (await call(c, "GET", "/api/map", 404))["error"] == "no_map"
        assert (await call(c, "POST", "/api/identify", 404, json={"index": 1}))["error"] == "no_map"

        state = await call(c, "POST", "/api/map?name=tree.csv", data=SAMPLE)
        info = dict(state["map"])
        map_id = info.pop("id")
        assert info == {"name": "tree.csv", "count": 447, "found": 252, "missing": 195, "up": "y"}
        bad = await call(c, "POST", "/api/map", 400, data=b"\xff\xfe")
        assert bad["error"] == "invalid_map"
        await call(c, "POST", "/api/map", 400, data=b"a,b\n1,2\n")
        await call(c, "POST", "/api/map", 413, data=b"x" * (5 * 1024 * 1024 + 1))
        points = await call(c, "GET", "/api/map")
        assert (len(points["positions"]), len(points["known"])) == (447 * 3, 447)

        state = await call(c, "PATCH", "/api/settings", json={"map": {"led_count": 500}})
        assert state["map"]["count"] == 500
        assert state["map"]["id"] != map_id
        for patch in ({"map": {"led_count": 1}}, {"output": {"fps": 0}}):
            error = await call(c, "PATCH", "/api/settings", 400, json=patch)
            assert error["error"] == "invalid_settings"
        await call(c, "PATCH", "/api/settings", 400, data=b"{")
        assert (await call(c, "GET", "/api/state"))["map"] == state["map"]

        assert await call(c, "POST", "/api/identify", json={"index": 3}) == {"index": 3}
        assert (await call(c, "GET", "/api/state"))["status"]["identify"] == 3
        await call(c, "POST", "/api/identify", 400, json={"index": 500})
        assert await call(c, "POST", "/api/identify", json={"index": None}) == {"index": None}

    async def after_restart(c: Client) -> None:
        state = await call(c, "GET", "/api/state")
        assert (state["map"]["name"], state["map"]["count"]) == ("tree.csv", 500)
        assert (await call(c, "DELETE", "/api/map"))["map"] is None
        assert not (tmp_path / "map.csv").exists()

    run(tmp_path, first)
    run(tmp_path, after_restart)


def test_only_ingress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("L3D_ALLOW_ANY_CLIENT")

    async def scenario(c: Client) -> None:
        await call(c, "GET", "/healthz")
        for path in ("/", "/api/state", "/api/ws"):
            assert (await call(c, "GET", path, 403))["error"] == "forbidden"

    run(tmp_path, scenario)


def test_websocket(tmp_path: Path) -> None:
    async def main() -> None:
        app = create_app(tmp_path)
        engine = app[API].engine
        async with TestClient(TestServer(app)) as c:
            async with asyncio.timeout(5), c.ws_connect("/api/ws") as ws:
                assert (await ws.receive_json())["type"] == "state"
                await call(c, "POST", "/api/map", data=SAMPLE)
                state = (await ws.receive_json())["state"]
                assert state["map"]["count"] == 447
                message = await ws.receive()
                while message.type is WSMsgType.TEXT:
                    message = await ws.receive()
                assert message.type is WSMsgType.BINARY
                assert len(message.data) == 447 * 3
                assert engine.viewers == 1
            async with asyncio.timeout(2):
                while engine.viewers:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)

    asyncio.run(main())


def test_wled_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def info(_: web.Request) -> web.Response:
        return web.json_response({"name": "Tree", "ver": "0.15.0", "leds": {"count": 447}})

    async def scenario(c: Client) -> None:
        fake = web.Application()
        fake.router.add_get("/json/info", info)
        async with TestServer(fake) as server:
            monkeypatch.setenv("L3D_WLED_HTTP_PORT", str(server.port))
            reply = await call(c, "POST", "/api/wled/test", json={"host": "127.0.0.1"})
            assert reply == {"ok": True, "name": "Tree", "version": "0.15.0", "led_count": 447}
        for host in ("127.0.0.1", "x/y", "", None):
            assert not (await call(c, "POST", "/api/wled/test", json={"host": host}))["ok"]

    run(tmp_path, scenario)


def test_static(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    static = tmp_path / "static"
    (static / "vendor").mkdir(parents=True)
    (static / "index.html").write_text("<p>hi")
    (static / "vendor" / "three.js").write_text("1")
    (tmp_path / "secret.txt").write_text("x")
    monkeypatch.setattr("led_3d_effects.server.STATIC", static)

    async def scenario(c: Client) -> None:
        for path, kind in (("/", "text/html"), ("/vendor/three.js", "text/javascript")):
            async with c.get(path) as reply:
                assert (reply.status, reply.content_type) == (200, kind)
                assert reply.headers["Cache-Control"] == "no-cache"
        for path in ("/..%2fsecret.txt", "/vendor", "/api/nope", "/a%00"):
            await call(c, "GET", path, 404)

    run(tmp_path, scenario)

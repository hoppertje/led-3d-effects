"""Access for the Home Assistant integration: token, discovery and the state-only WebSocket."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from led_3d_effects.discovery import announce
from led_3d_effects.server import API, create_app


def test_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("L3D_ALLOW_ANY_CLIENT", raising=False)

    async def main() -> None:
        app = create_app(tmp_path)
        good = {"Authorization": f"Bearer {app[API].token}"}
        async with TestClient(TestServer(app)) as client:
            for headers in ({}, {"Authorization": "Bearer x"}, {"Authorization": "Bearer \u00e9"}):
                assert (await client.get("/api/state", headers=headers)).status == 403
                assert (await client.get("/api/ws", headers=headers)).status == 403
            assert (await client.get("/api/state", headers=good)).status == 200
            assert (await client.get("/", headers=good)).status == 403  # the API only
            async with client.ws_connect("/api/ws?frames=0", headers=good) as ws:
                message = await ws.receive(timeout=3)
                assert message.type is WSMsgType.TEXT
                assert json.loads(message.data)["type"] == "state"
                assert app[API].engine.viewers == 0
        assert create_app(tmp_path)[API].token == app[API].token  # kept across restarts

    asyncio.run(main())


def test_announce(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[dict[str, Any]] = []

    async def discovery(request: web.Request) -> web.Response:
        assert request.headers["Authorization"] == "Bearer super"
        received.append(await request.json())
        return web.json_response({"result": "ok"})

    async def main() -> None:
        app = web.Application()
        app.router.add_post("/discovery", discovery)
        async with TestServer(app) as server:
            monkeypatch.setenv("L3D_SUPERVISOR_URL", str(server.make_url("")).rstrip("/"))
            monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
            await announce("secret")  # does nothing outside Home Assistant
            monkeypatch.setenv("SUPERVISOR_TOKEN", "super")
            await announce("secret")

    asyncio.run(main())
    (message,) = received
    assert message["service"] == "led_3d_effects"
    assert message["config"]["token"] == "secret"
    assert set(message["config"]) == {"host", "port", "token"}

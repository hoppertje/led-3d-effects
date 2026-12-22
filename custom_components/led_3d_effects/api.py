"""Client for the API of the LED 3D Effects add-on."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import aiohttp

TIMEOUT = aiohttp.ClientTimeout(total=10)


class ApiError(Exception):
    """The add-on cannot be reached, or refuses a request."""


class AuthError(ApiError):
    """The token is wrong."""


class Led3dClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, token: str) -> None:
        self._session = session
        self._base = f"http://{host}:{port}/api"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._ws: aiohttp.ClientWebSocketResponse | None = None

    async def _request(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        try:
            async with self._session.request(
                method, f"{self._base}/{path}", json=body, headers=self._headers, timeout=TIMEOUT
            ) as reply:
                if reply.status in (401, 403):
                    raise AuthError("The add-on refuses the token")
                data: dict[str, Any] = await reply.json()
                if reply.status != 200:
                    raise ApiError(data.get("message", f"HTTP {reply.status}"))
                return data
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ApiError(f"Cannot reach the add-on: {err or type(err).__name__}") from err

    async def state(self) -> dict[str, Any]:
        return await self._request("GET", "state")

    async def patch(self, settings: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PATCH", "settings", settings)

    async def apply_preset(self, name: str) -> dict[str, Any]:
        return await self._request("POST", "presets/apply", {"name": name})

    async def trigger(self, name: str) -> None:
        await self._request("POST", "trigger", {"name": name})

    @property
    def connected(self) -> bool:
        """Whether the WebSocket to the add-on is open, so that sound can be passed on."""
        return self._ws is not None and not self._ws.closed

    async def forward_sound(self, queue: asyncio.Queue[bytes]) -> None:
        """Send sound over the open WebSocket. Without a connection it is dropped."""
        while True:
            packet = await queue.get()
            if self._ws is not None and self.connected:
                with contextlib.suppress(aiohttp.ClientError, ConnectionError):
                    await self._ws.send_bytes(packet)

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        """Yield the state on every change (and every 2 s) until the connection ends."""
        try:
            async with self._session.ws_connect(
                f"{self._base}/ws?frames=0", headers=self._headers, heartbeat=30
            ) as ws:
                self._ws = ws
                while True:
                    # The add-on sends every 2 s, so silence means that it is gone
                    message = await ws.receive(timeout=15)
                    if message.type is not aiohttp.WSMsgType.TEXT:
                        return
                    data = message.json()
                    if data.get("type") == "state":
                        yield data["state"]
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                raise AuthError("The add-on refuses the token") from err
            raise ApiError(str(err)) from err
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise ApiError(str(err) or type(err).__name__) from err
        finally:
            self._ws = None

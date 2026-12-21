"""Announce the add-on to Home Assistant, which then offers to set up the integration."""

import asyncio
import logging
import os
import socket
from typing import Any

import aiohttp

log = logging.getLogger(__name__)

SERVICE = "led_3d_effects"
ATTEMPTS = 5


def connection(token: str) -> dict[str, Any]:
    """What the integration needs to reach the add-on over Home Assistant's own network."""
    port = int(os.environ.get("L3D_PORT") or 8099)
    return {"host": socket.gethostname(), "port": port, "token": token}


async def announce(token: str) -> None:
    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if not supervisor_token:
        return  # not running as an add-on
    url = os.environ.get("L3D_SUPERVISOR_URL") or "http://supervisor"
    message = {"service": SERVICE, "config": connection(token)}
    headers = {"Authorization": f"Bearer {supervisor_token}"}
    timeout = aiohttp.ClientTimeout(total=10)
    error = ""
    for attempt in range(ATTEMPTS):
        await asyncio.sleep(attempt * 5)
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout, headers=headers) as session,
                session.post(f"{url}/discovery", json=message) as reply,
            ):
                if reply.status == 200:
                    log.info("Announced the add-on to Home Assistant")
                    return
                error = f"HTTP {reply.status}"
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            error = str(err) or type(err).__name__
    log.warning("Cannot announce the add-on to Home Assistant: %s", error)

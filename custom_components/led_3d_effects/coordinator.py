"""Keeps the state of the add-on up to date through its WebSocket."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ApiError, AuthError, Led3dClient
from .const import DOMAIN
from .sound import SoundStatus

_LOGGER = logging.getLogger(__name__)

RETRY_SECONDS = (2, 5, 10, 30)

type Led3dConfigEntry = ConfigEntry[Led3dCoordinator]


def _without_fps(state: dict[str, Any]) -> dict[str, Any]:
    """The measured fps differs in every message and would cause needless updates."""
    status = {k: v for k, v in state["status"].items() if k != "fps"}
    return {**state, "status": status}


class Led3dCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    config_entry: Led3dConfigEntry

    def __init__(self, hass: HomeAssistant, entry: Led3dConfigEntry, client: Led3dClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, always_update=False)
        self.client = client
        self.sound = SoundStatus()

    @property
    def device_name(self) -> str:
        """The name of the WLED device, or empty until it is set up in the app."""
        wled = self.data["settings"]["wled"]
        name: str = wled.get("name", "")  # absent until the add-on is updated to 0.6.0 too
        return name if wled["host"] else ""

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return _without_fps(await self.client.state())
        except AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ApiError as err:
            raise UpdateFailed(str(err)) from err

    async def async_listen(self) -> None:
        """Runs as a background task for as long as the config entry is loaded."""
        attempt = 0
        while True:
            error: Exception = ApiError("The connection was closed")
            try:
                async for state in self.client.listen():
                    attempt = 0
                    data = _without_fps(state)
                    if data != self.data or not self.last_update_success:
                        self.async_set_updated_data(data)
            except AuthError:
                self.config_entry.async_start_reauth(self.hass)
                self.async_set_update_error(ApiError("The add-on refuses the token"))
                return
            except ApiError as err:
                error = err
            self.async_set_update_error(error)
            await asyncio.sleep(RETRY_SECONDS[min(attempt, len(RETRY_SECONDS) - 1)])
            attempt += 1

    async def async_patch(self, settings: dict[str, Any]) -> None:
        await self._async_change(self.client.patch(settings))

    async def async_apply_preset(self, name: str) -> None:
        await self._async_change(self.client.apply_preset(name))

    async def _async_change(self, request: Awaitable[dict[str, Any]]) -> None:
        try:
            state = await request
        except ApiError as err:
            raise HomeAssistantError(str(err)) from err
        self.async_set_updated_data(_without_fps(state))

    async def async_trigger(self, name: str) -> None:
        try:
            await self.client.trigger(name)
        except ApiError as err:
            raise HomeAssistantError(str(err)) from err

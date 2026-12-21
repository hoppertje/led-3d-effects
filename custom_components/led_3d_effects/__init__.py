"""Control the LED 3D Effects add-on from Home Assistant."""

from __future__ import annotations

import asyncio

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import Led3dClient
from .coordinator import Led3dConfigEntry, Led3dCoordinator
from .sound import async_receive

PLATFORMS = [Platform.BUTTON, Platform.LIGHT, Platform.NUMBER, Platform.SELECT, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: Led3dConfigEntry) -> bool:
    client = Led3dClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data[CONF_TOKEN],
    )
    coordinator = Led3dCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, coordinator.async_listen(), "led_3d_effects listen")
    sound: asyncio.Queue[bytes] = asyncio.Queue(maxsize=8)
    entry.async_create_background_task(hass, async_receive(sound), "led_3d_effects sound")
    entry.async_create_background_task(hass, client.forward_sound(sound), "led_3d_effects forward")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Led3dConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

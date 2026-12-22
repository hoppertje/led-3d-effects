"""Shows whether Home Assistant receives music from a WLED (UDP Sound Sync)."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from .coordinator import Led3dConfigEntry, Led3dCoordinator
from .entity import Led3dEntity, async_add_device_entities

INTERVAL = timedelta(seconds=2)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_device_entities(entry, async_add_entities, lambda c: [SoundSyncSensor(c)])


class SoundSyncSensor(Led3dEntity, BinarySensorEntity):
    """On while Sound Sync packets reach Home Assistant, whether they carry sound or silence."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Led3dCoordinator) -> None:
        super().__init__(coordinator, "sound_sync")
        self._packets = coordinator.sound.packets
        self._at = time.monotonic()
        self._rate = 0.0

    @property
    def available(self) -> bool:
        return True  # it is about Home Assistant itself, so also useful without the add-on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._measure, INTERVAL))

    @callback
    def _measure(self, _now: Any) -> None:
        status, now = self.coordinator.sound, time.monotonic()
        self._rate = (status.packets - self._packets) / max(now - self._at, 0.001)
        self._packets, self._at = status.packets, now
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return self.coordinator.sound.receiving

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self.coordinator.sound
        return {
            "source": status.source if status.receiving else None,
            "packets_per_second": round(self._rate, 1),
            "listening": status.listening,
            "error": status.error,
            "addon_connected": self.coordinator.client.connected,
        }

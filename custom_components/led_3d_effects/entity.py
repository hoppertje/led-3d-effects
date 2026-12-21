"""Base class of the entities."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import Led3dCoordinator


class Led3dEntity(CoordinatorEntity[Led3dCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: Led3dCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        entry_id = entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=entry.title,  # chosen by the user; the entity IDs follow from it
            sw_version=coordinator.data["version"],
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def settings(self) -> dict[str, Any]:
        settings: dict[str, Any] = self.coordinator.data["settings"]
        return settings

    @property
    def effect_name(self) -> str:
        """The effect that is showing now, also while cycling."""
        name: str = self.coordinator.data["status"]["effect"]
        return name

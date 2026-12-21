"""Base class of the entities."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import Led3dConfigEntry, Led3dCoordinator


@callback
def async_add_device_entities(
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    create: Callable[[Led3dCoordinator], Iterable[Entity]],
) -> None:
    """Add the entities once the WLED device has a name, as their IDs follow from it."""
    coordinator = entry.runtime_data
    added = False

    @callback
    def check() -> None:
        nonlocal added
        if not added and coordinator.device_name:
            added = True
            async_add_entities(create(coordinator))

    entry.async_on_unload(coordinator.async_add_listener(check))
    check()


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
            name=coordinator.device_name,
            manufacturer="WLED",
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

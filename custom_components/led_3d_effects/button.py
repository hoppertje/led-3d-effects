"""One button for every effect that plays once, such as a flash or a rocket."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Led3dConfigEntry, Led3dCoordinator
from .entity import Led3dEntity, async_add_device_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_device_entities(
        entry,
        async_add_entities,
        lambda c: [TriggerButton(c, trigger) for trigger in c.data["triggers"]],
    )


class TriggerButton(Led3dEntity, ButtonEntity):
    def __init__(self, coordinator: Led3dCoordinator, trigger: dict[str, Any]) -> None:
        super().__init__(coordinator, f"trigger_{trigger['name']}")
        self._trigger = trigger["name"]
        self._attr_name = trigger["label"]
        self._attr_translation_key = "trigger"

    async def async_press(self) -> None:
        await self.coordinator.async_trigger(self._trigger)

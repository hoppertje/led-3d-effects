"""Choose one of the presets that were saved in the app."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Led3dConfigEntry
from .entity import Led3dEntity, async_add_device_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_device_entities(entry, async_add_entities, lambda c: [PresetSelect(c, "preset")])


class PresetSelect(Led3dEntity, SelectEntity):
    @property
    def options(self) -> list[str]:
        return [preset["name"] for preset in self.settings["presets"]]

    @property
    def current_option(self) -> str | None:
        """None when the current look is not, or no longer, that of a preset."""
        name: str | None = self.coordinator.data["status"]["preset"]
        return name

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_apply_preset(option)

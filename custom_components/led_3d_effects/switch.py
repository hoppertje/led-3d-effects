"""Switches for the music and for going through the effects automatically."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Led3dConfigEntry
from .entity import Led3dEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([CycleSwitch(coordinator, "cycle"), MusicSwitch(coordinator, "music")])


class CycleSwitch(Led3dEntity, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return bool(self.settings["playback"]["cycle"])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_patch({"playback": {"cycle": True}})

    async def async_turn_off(self, **kwargs: Any) -> None:
        # Stay on the effect that is showing
        await self.coordinator.async_patch(
            {"playback": {"cycle": False, "effect": self.effect_name}}
        )


class MusicSwitch(Led3dEntity, SwitchEntity):
    """Let every effect follow the music that another WLED sends."""

    @property
    def is_on(self) -> bool:
        return bool(self.settings["music"]["react"])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_patch({"music": {"react": True}})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_patch({"music": {"react": False}})

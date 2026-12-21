"""Speed of the current effect and height of the slice."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Led3dConfigEntry
from .entity import Led3dEntity, async_add_device_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_device_entities(
        entry,
        async_add_entities,
        lambda c: [SpeedNumber(c, "speed"), SliceHeight(c, "slice_height")],
    )


class SpeedNumber(Led3dEntity, NumberEntity):
    """The speed is kept per effect; this follows the effect that is showing."""

    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 3
    _attr_native_step = 0.05

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        speed: float | None = self.settings["params"][self.effect_name].get("speed")
        return speed

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_patch({"params": {self.effect_name: {"speed": value}}})


class SliceHeight(Led3dEntity, NumberEntity):
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = PERCENTAGE

    @property
    def native_value(self) -> float:
        return round(float(self.settings["params"]["slice"]["height"]) * 100, 1)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_patch({"params": {"slice": {"height": value / 100}}})

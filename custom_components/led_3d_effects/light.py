"""The tree as a light: on/off, brightness and effect."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import Led3dConfigEntry, Led3dCoordinator
from .entity import Led3dEntity, async_add_device_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Led3dConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_device_entities(entry, async_add_entities, lambda c: [TreeLight(c)])


class TreeLight(Led3dEntity, LightEntity):
    _attr_name = None  # the device's own name
    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}  # noqa: RUF012
    _attr_supported_features = LightEntityFeature.EFFECT

    def __init__(self, coordinator: Led3dCoordinator) -> None:
        super().__init__(coordinator, "tree")

    @property
    def _labels(self) -> dict[str, str]:
        return {e["name"]: e["label"] for e in self.coordinator.data["effects"]}

    @property
    def is_on(self) -> bool:
        return bool(self.settings["output"]["enabled"])

    @property
    def brightness(self) -> int:
        return round(float(self.settings["output"]["brightness"]) * 255)

    @property
    def effect_list(self) -> list[str]:
        return list(self._labels.values())

    @property
    def effect(self) -> str | None:
        return self._labels.get(self.effect_name)

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self.coordinator.data["map"] is None:
            raise HomeAssistantError("Upload the MariMapper CSV in the LED 3D Effects app first")
        if not self.settings["wled"]["host"]:
            raise HomeAssistantError("Enter the WLED address in the LED 3D Effects app first")
        output: dict[str, Any] = {"enabled": True}
        patch: dict[str, Any] = {"output": output}
        if ATTR_BRIGHTNESS in kwargs:
            output["brightness"] = round(kwargs[ATTR_BRIGHTNESS] / 255, 4)
        elif self.settings["output"]["brightness"] == 0:
            output["brightness"] = 0.6  # otherwise "on" would stay dark
        if (label := kwargs.get(ATTR_EFFECT)) is not None:
            # Automations may use the label or the name
            names = {**{n: n for n in self._labels}, **{v: k for k, v in self._labels.items()}}
            if label not in names:
                raise ServiceValidationError(f"Unknown effect: {label}")
            patch["playback"] = {"effect": names[label], "cycle": False}
        await self.coordinator.async_patch(patch)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_patch({"output": {"enabled": False}})

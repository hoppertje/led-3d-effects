"""Settings and the uploaded map, stored in the data directory."""

import json
import logging
import math
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .effects import EFFECTS, default_params
from .ledmap import MAX_LEDS

log = logging.getLogger(__name__)

_LABEL = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
_HOST = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
MAX_PRESETS = 50
_NOT_CYCLED = ("solid", "slice", "height_test", "spectrum", "bass_pulse", "level_meter")


class SettingsError(ValueError):
    """Invalid settings; the message is meant for the user."""


def validate_host(value: str) -> str:
    """Return the stripped host, or raise ValueError. An empty host is allowed."""
    value = value.strip()
    if value and (len(value) > 253 or not _HOST.fullmatch(value)):
        raise ValueError("enter only a host name or IP address, such as 192.168.1.50")
    return value


def _check_param(schema: dict[str, Any], value: Any) -> Any:
    label = schema["label"]
    if schema["type"] == "color":
        if not isinstance(value, str) or not _COLOUR.fullmatch(value):
            raise ValueError(f"{label} must be a colour such as #ff8800")
        return value.lower()
    low, high = schema["min"], schema["max"]
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a number")
    if not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value


def _check_effect(name: str) -> str:
    if name not in EFFECTS:
        raise ValueError(f"unknown effect '{name[:50]}'")
    return name


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WledSettings(_Model):
    name: str = Field("", max_length=50)  # the name of the device in Home Assistant
    host: str = ""
    port: int = Field(4048, ge=1, le=65535)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return value.strip()

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return validate_host(value)


class OutputSettings(_Model):
    enabled: bool = False
    brightness: float = Field(0.6, ge=0, le=1)
    gamma: float = Field(2.2, ge=1, le=3)
    fps: int = Field(40, ge=5, le=60)
    fast_flashes: bool = False  # lift the limit of 3 flashes per second


class MapSettings(_Model):
    up: Literal["auto", "x", "y", "z"] = "auto"
    flip: bool = False
    led_count: int | None = Field(None, ge=1, le=MAX_LEDS)


class PlaybackSettings(_Model):
    effect: str = "rainbow_spin"
    cycle: bool = False
    duration: float = Field(30, ge=3, le=3600)
    transition: float = Field(1, ge=0, le=10)  # seconds to fade between effects and on/off
    cycle_effects: list[str] = Field(
        default_factory=lambda: [n for n in EFFECTS if n not in _NOT_CYCLED]
    )

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        return _check_effect(value)

    @field_validator("cycle_effects")
    @classmethod
    def _cycle_effects(cls, value: list[str]) -> list[str]:
        return [_check_effect(n) for n in dict.fromkeys(value)]


class MusicSettings(_Model):
    react: bool = False  # let the ordinary effects follow the music too
    sensitivity: float = Field(1, ge=0.2, le=4)


def _check_params(name: str, params: dict[str, Any]) -> dict[str, Any]:
    schemas = {p["key"]: p for p in EFFECTS[_check_effect(name)].params}
    for key in params:
        if key not in schemas:
            raise ValueError(f"effect '{name}' has no setting '{key[:50]}'")
    return {key: _check_param(schemas[key], item) for key, item in params.items()}


class Preset(_Model):
    """A saved look: what is playing, with its settings and the brightness."""

    name: str = Field(min_length=1, max_length=40)
    brightness: float = Field(ge=0, le=1)
    effect: str
    cycle: bool = False
    duration: float | None = Field(None, ge=3, le=3600)  # these two only while cycling
    cycle_effects: list[str] | None = None
    params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    react: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, value: Any) -> Any:
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        return _check_effect(value)

    @field_validator("cycle_effects")
    @classmethod
    def _cycle_effects(cls, value: list[str] | None) -> list[str] | None:
        return value and [_check_effect(n) for n in value]

    @field_validator("params")
    @classmethod
    def _params(cls, value: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        return {name: _check_params(name, params) for name, params in value.items()}

    def patch(self) -> dict[str, Any]:
        """The change to the settings that brings this look back."""
        playback: dict[str, Any] = {"effect": self.effect, "cycle": self.cycle}
        if self.cycle:
            playback |= {"duration": self.duration, "cycle_effects": self.cycle_effects}
        return {
            "output": {"brightness": self.brightness},
            "playback": {k: v for k, v in playback.items() if v is not None},
            "params": self.params,
            "music": {"react": self.react},
        }


class Settings(_Model):
    wled: WledSettings = Field(default_factory=WledSettings)
    output: OutputSettings = Field(default_factory=OutputSettings)
    map: MapSettings = Field(default_factory=MapSettings)
    playback: PlaybackSettings = Field(default_factory=PlaybackSettings)
    music: MusicSettings = Field(default_factory=MusicSettings)
    params: dict[str, dict[str, Any]] = Field(default_factory=dict, validate_default=True)
    presets: list[Preset] = Field(default_factory=list, max_length=MAX_PRESETS)

    @field_validator("params")
    @classmethod
    def _params(cls, value: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        result = {name: default_params(name) for name in EFFECTS}
        for name, params in value.items():
            result[_check_effect(name)] |= _check_params(name, params)
        return result

    def preset(self, name: str) -> Preset:
        """The current look as a preset."""
        playback = self.playback
        shown = {playback.effect, *(playback.cycle_effects if playback.cycle else ())}
        return Preset(
            name=name,
            brightness=self.output.brightness,
            effect=playback.effect,
            cycle=playback.cycle,
            duration=playback.duration if playback.cycle else None,
            cycle_effects=playback.cycle_effects if playback.cycle else None,
            params={n: p for n, p in self.params.items() if n in shown},
            react=self.music.react,
        )

    def active_preset(self) -> str | None:
        """The name of the preset that is the same as the current look."""
        return next((p.name for p in self.presets if p == self.preset(p.name)), None)


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in patch.items():
        old = out.get(key)
        both = isinstance(old, dict) and isinstance(value, dict)
        out[key] = _merge(old, value) if both else value  # type: ignore[arg-type]
    return out


def apply_patch(settings: Settings, patch: Any) -> Settings:
    """Deep-merge a partial settings object. Raises SettingsError."""
    if not isinstance(patch, dict):
        raise SettingsError("The settings must be a JSON object.")
    try:
        return Settings.model_validate(_merge(settings.model_dump(), patch))
    except ValidationError as err:
        first = err.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise SettingsError(f"{where}: {first['msg'].removeprefix('Value error, ')}") from None


def _drop_unknown(raw: dict[str, Any]) -> dict[str, Any]:
    """Remove what this version doesn't know, so that another version's file still loads."""
    out = {k: v for k, v in raw.items() if k in Settings.model_fields}
    for section, default in Settings():
        if isinstance(default, BaseModel) and isinstance(out.get(section), dict):
            known = type(default).model_fields
            out[section] = {k: v for k, v in out[section].items() if k in known}
    names = list(EFFECTS)  # a list, as the values in the file may be unhashable
    playback = out.get("playback")
    if isinstance(playback, dict):
        if playback.get("effect") not in names:
            playback.pop("effect", None)
        if isinstance(playback.get("cycle_effects"), list):
            playback["cycle_effects"] = [n for n in playback["cycle_effects"] if n in names]
    if isinstance(out.get("params"), dict):
        params: dict[str, dict[str, Any]] = {}
        for name, values in out["params"].items():
            if name not in EFFECTS or not isinstance(values, dict):
                continue
            params[name] = {}
            for schema in EFFECTS[name].params:
                try:
                    params[name][schema["key"]] = _check_param(schema, values[schema["key"]])
                except KeyError, ValueError:
                    continue  # the default is used
        out["params"] = params
    if isinstance(out.get("presets"), list):
        presets = []
        for item in out["presets"]:
            try:
                presets.append(Preset.model_validate(item).model_dump())
            except ValidationError:
                log.warning("Dropped a preset that this version cannot use")
        out["presets"] = presets
    return out


def _write(path: Path, text: str) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="")
    temp.replace(path)


@dataclass(frozen=True)
class StoredMap:
    csv: str
    name: str
    id: str  # changes on every upload


class Store:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self._settings = data_dir / "settings.json"
        self._csv = data_dir / "map.csv"
        self._meta = data_dir / "map_meta.json"
        self._token = data_dir / "token"

    def load_settings(self) -> Settings:
        try:
            raw = json.loads(self._settings.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not a JSON object")
            return Settings.model_validate(_drop_unknown(raw))
        except FileNotFoundError:
            return Settings()
        except OSError as err:
            log.error("Cannot read the settings, using defaults: %s", err)
            return Settings()
        except (ValueError, RecursionError) as err:
            broken = self._settings.with_name("settings.json.broken")
            log.error("Settings are broken, using defaults. Kept as %s: %s", broken.name, err)
            try:
                os.replace(self._settings, broken)  # noqa: PTH105
            except OSError as move_err:
                log.error("Cannot set the broken settings aside: %s", move_err)
            return Settings()

    def save_settings(self, settings: Settings) -> None:
        _write(self._settings, settings.model_dump_json(indent=2))

    def token(self) -> str:
        """The secret that lets the Home Assistant integration use the API."""
        try:
            token = self._token.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if not token:
            token = secrets.token_hex(24)
            _write(self._token, token)
            self._token.chmod(0o600)
        return token

    def load_map(self) -> StoredMap | None:
        try:
            csv = self._csv.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as err:
            log.error("Cannot read the stored map: %s", err)
            return None
        name, map_id = "map.csv", str(self._csv.stat().st_mtime_ns // 1_000_000)
        try:
            meta = json.loads(self._meta.read_text(encoding="utf-8"))
            name, map_id = str(meta["name"]), str(meta["id"])
        except (OSError, ValueError, KeyError, TypeError) as err:
            log.warning("Cannot read the name of the stored map: %s", err)
        return StoredMap(csv, name, map_id)

    def save_map(self, csv: str, name: str) -> StoredMap:
        stored = StoredMap(csv, name, str(time.time_ns() // 1_000_000))
        _write(self._csv, csv)
        _write(self._meta, json.dumps({"name": name, "id": stored.id}))
        return stored

    def delete_map(self) -> None:
        self._csv.unlink(missing_ok=True)
        self._meta.unlink(missing_ok=True)

"""Setup: found through the add-on's discovery, or by entering the details."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .api import ApiError, AuthError, Led3dClient
from .const import DEFAULT_PORT, DOMAIN

KEYS = (CONF_HOST, CONF_PORT, CONF_TOKEN)


class Led3dConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    _discovered: dict[str, Any]

    async def _check(self, data: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
        """Return the add-on's instance id and the errors for the form."""
        client = Led3dClient(
            async_get_clientsession(self.hass), data[CONF_HOST], data[CONF_PORT], data[CONF_TOKEN]
        )
        try:
            return str((await client.state())["instance"]), {}
        except AuthError:
            return "", {"base": "invalid_auth"}
        except ApiError, KeyError:
            return "", {"base": "cannot_connect"}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._async_abort_entries_match({CONF_HOST: user_input[CONF_HOST]})
            data = {key: user_input[key] for key in KEYS}
            instance, errors = await self._check(data)
            if not (name := user_input[CONF_NAME].strip()):
                errors[CONF_NAME] = "name_required"
            if not errors:
                await self.async_set_unique_id(instance)
                self._abort_if_unique_id_configured(updates=data)
                return self.async_create_entry(title=name, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                vol.Required(CONF_TOKEN): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> ConfigFlowResult:
        config = discovery_info.config
        self._discovered = {key: config[key] for key in KEYS}
        # Home Assistant removes the entry with this id when the add-on is uninstalled
        await self.async_set_unique_id(discovery_info.uuid)
        self._abort_if_unique_id_configured(updates=self._discovered)
        self._async_abort_entries_match({CONF_HOST: self._discovered[CONF_HOST]})
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            _, errors = await self._check(self._discovered)
            if not (name := user_input[CONF_NAME].strip()):
                errors[CONF_NAME] = "name_required"
            if not errors:
                return self.async_create_entry(title=name, data=self._discovered)
        return self.async_show_form(
            step_id="hassio_confirm",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_NAME): str}), user_input
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            entry = self._get_reauth_entry()
            _, errors = await self._check({**entry.data, **user_input})
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            errors=errors,
        )

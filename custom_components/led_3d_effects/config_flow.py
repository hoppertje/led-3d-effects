"""Setup: the add-on is found by itself, or else by entering its details."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohasupervisor import SupervisorError
from homeassistant.config_entries import SOURCE_HASSIO, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .api import ApiError, AuthError, Led3dClient
from .const import DEFAULT_PORT, DOMAIN

_LOGGER = logging.getLogger(__name__)

TITLE = "LED 3D Effects"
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

    async def _find_addon(self) -> tuple[dict[str, Any], str] | None:
        """The details and id with which the running add-on announced itself."""
        if not is_hassio(self.hass):
            return None
        # Only exists in installations with add-ons
        from homeassistant.components.hassio import get_supervisor_client

        try:
            messages = await get_supervisor_client(self.hass).discovery.list()
        except SupervisorError as err:
            _LOGGER.warning("Cannot look for the add-on: %s", err)
            return None
        for message in messages:
            if message.service == DOMAIN:
                return {key: message.config[key] for key in KEYS}, message.uuid.hex
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors: dict[str, str] = {}
        if user_input is not None:
            instance, errors = await self._check(user_input)
            if not errors:
                await self.async_set_unique_id(instance)
                return self.async_create_entry(title=TITLE, data=user_input)
        elif addon := await self._find_addon():
            user_input, uuid = addon
            _, errors = await self._check(user_input)
            if not errors:
                # The add-on may also be waiting under Discovered
                await self.async_set_unique_id(uuid, raise_on_progress=False)
                return self.async_create_entry(title=TITLE, data=user_input)
        schema = vol.Schema(
            {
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
        for entry in self._async_current_entries(include_ignore=False):
            # A reinstalled add-on has a new token
            if (
                entry.source == SOURCE_HASSIO
                or entry.data[CONF_HOST] == self._discovered[CONF_HOST]
            ) and self.hass.config_entries.async_update_entry(
                entry, data=self._discovered, unique_id=discovery_info.uuid
            ):
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return self.async_abort(reason="already_configured")
        self._abort_if_unique_id_configured()  # ignored by the user
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if self._async_current_entries(include_ignore=False):
                return self.async_abort(reason="already_configured")
            _, errors = await self._check(self._discovered)
            if not errors:
                return self.async_create_entry(title=TITLE, data=self._discovered)
        self._set_confirm_only()
        return self.async_show_form(step_id="hassio_confirm", errors=errors)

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

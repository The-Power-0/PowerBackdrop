"""Config flow for a single Fire TV / Android TV device."""
from __future__ import annotations

import secrets
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME

from .const import CONF_ADB_ENTITY, CONF_DEVICE_ID, CONF_RESOLUTION, CONF_TOKEN, DOMAIN, RESOLUTIONS
from .library import valid_device_id, valid_token


class PowerBackdropConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._token = secrets.token_urlsafe(32)

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            device_id = user_input[CONF_DEVICE_ID].strip().lower()
            token = user_input[CONF_TOKEN].strip()
            adb = user_input.get(CONF_ADB_ENTITY, "").strip()
            if not valid_device_id(device_id):
                errors[CONF_DEVICE_ID] = "invalid_device"
            if not valid_token(token):
                errors[CONF_TOKEN] = "invalid_token"
            if adb and not adb.startswith("media_player."):
                errors[CONF_ADB_ENTITY] = "invalid_adb"
            if not errors:
                await self.async_set_unique_id(device_id)
                self._abort_if_unique_id_configured()
                user_input.update({CONF_DEVICE_ID: device_id, CONF_TOKEN: token, CONF_ADB_ENTITY: adb})
                return self.async_create_entry(title=user_input[CONF_NAME], data=user_input)
        schema = vol.Schema({
            vol.Required(CONF_NAME, default="Living Room TV"): str,
            vol.Required(CONF_DEVICE_ID, default="living_room"): str,
            vol.Required(CONF_TOKEN, default=self._token): str,
            vol.Required(CONF_RESOLUTION, default="1080p"): vol.In(list(RESOLUTIONS)),
            vol.Optional(CONF_ADB_ENTITY, default=""): str,
        })
        return self.async_show_form(step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input or {}), errors=errors)

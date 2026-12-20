"""Refresh library button."""
from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_DEVICE_ID, DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RefreshButton(hass.data[DOMAIN], entry)])


class RefreshButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "Refresh wallpaper library"
    _attr_icon = "mdi:folder-sync"

    def __init__(self, runtime, entry):
        self.runtime = runtime
        device = entry.data[CONF_DEVICE_ID]
        self._attr_unique_id = f"{device}_refresh_library"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device)}, name=entry.title,
            manufacturer="PowerBackdrop", model="Android TV wallpaper provider")

    async def async_press(self):
        await self.runtime.scan()

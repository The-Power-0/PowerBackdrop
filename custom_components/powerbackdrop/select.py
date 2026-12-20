"""Per-TV wallpaper selection."""
from homeassistant.components.select import SelectEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import REFRESH_SIGNAL, Runtime
from .const import CONF_DEVICE_ID, CONF_WALLPAPER, DOMAIN, NONE


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([WallpaperSelect(hass.data[DOMAIN], entry)])


class WallpaperSelect(SelectEntity):
    _attr_has_entity_name = True
    _attr_name = "Wallpaper"
    _attr_icon = "mdi:wallpaper"
    _attr_should_poll = False

    def __init__(self, runtime: Runtime, entry):
        self.runtime = runtime
        self.entry = entry
        device = entry.data[CONF_DEVICE_ID]
        self._attr_unique_id = f"{device}_wallpaper"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device)}, name=entry.title,
            manufacturer="PowerBackdrop", model="Android TV wallpaper provider")

    @property
    def options(self):
        return [NONE, *self.runtime.names]

    @property
    def current_option(self):
        selected = self.entry.data.get(CONF_WALLPAPER, NONE)
        return selected if selected in self.options else NONE

    async def async_added_to_hass(self):
        self.async_on_remove(async_dispatcher_connect(self.hass, REFRESH_SIGNAL, self.async_write_ha_state))

    async def async_select_option(self, option):
        await self.runtime.select(self.entry, option)

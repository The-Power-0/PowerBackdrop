"""Manage a shared local wallpaper library and per-TV selections."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import logging

from aiohttp import web
import voluptuous as vol

from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (API_PATH, CONF_ADB_ENTITY, CONF_DEVICE_ID, CONF_RESOLUTION, CONF_TOKEN,
                    CONF_WALLPAPER, DOMAIN, HEADER_TOKEN, NONE)
from .library import jpeg_wallpaper, scan_library, token_matches
from .launcher import LAUNCHERS, refresh_command

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SELECT, Platform.BUTTON]
REFRESH_SIGNAL = f"{DOMAIN}_updated"


@dataclass
class Runtime:
    hass: HomeAssistant
    root: Path
    entries: dict[str, ConfigEntry] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)

    async def scan(self) -> None:
        self.names = await self.hass.async_add_executor_job(scan_library, self.root)
        async_dispatcher_send(self.hass, REFRESH_SIGNAL)

    async def select(self, entry: ConfigEntry, filename: str) -> None:
        if filename != NONE:
            # Validate image before persisting a selection.
            try:
                await self.hass.async_add_executor_job(
                    jpeg_wallpaper, self.root, filename, entry.data[CONF_RESOLUTION]
                )
            except (ValueError, OSError) as exc:
                raise HomeAssistantError(f"Invalid wallpaper: {exc}") from exc
        self.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_WALLPAPER: filename})
        async_dispatcher_send(self.hass, REFRESH_SIGNAL)


class WallpaperView(HomeAssistantView):
    url = API_PATH
    name = "api:powerbackdrop:wallpaper"
    requires_auth = False

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    async def get(self, request: web.Request, device_id: str) -> web.Response:
        entry = self.runtime.entries.get(device_id)
        token = request.headers.get(HEADER_TOKEN, "")
        if entry is None or not token_matches(entry.data[CONF_TOKEN], token):
            return web.Response(status=401, headers={"Cache-Control": "no-store"})
        selected = entry.data.get(CONF_WALLPAPER, NONE)
        if selected == NONE:
            return web.Response(status=404)
        try:
            image, etag = await self.runtime.hass.async_add_executor_job(
                jpeg_wallpaper, self.runtime.root, selected, entry.data[CONF_RESOLUTION]
            )
        except (ValueError, OSError):
            return web.Response(status=404)
        quoted = f'"{etag}"'
        headers = {"ETag": quoted, "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
        if request.headers.get("If-None-Match") == quoted:
            return web.Response(status=304, headers=headers)
        return web.Response(body=image, content_type="image/jpeg", headers=headers)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    local = hass.config.media_dirs.get("local")
    root = Path(local) / "powerbackdrop" if local else Path(hass.config.path("powerbackdrop", "wallpapers"))
    runtime = Runtime(hass, root)
    hass.data[DOMAIN] = runtime
    hass.http.register_view(WallpaperView(runtime))

    async def refresh_library(_call: ServiceCall) -> None:
        await runtime.scan()

    def adb_targets(entries: list[ConfigEntry]) -> list[str]:
        if not hass.services.has_service("androidtv", "adb_command"):
            raise HomeAssistantError("Android Debug Bridge integration is not loaded")
        entities = []
        for entry in entries:
            adb = entry.data.get(CONF_ADB_ENTITY)
            if not adb:
                raise HomeAssistantError(f"No ADB entity configured for {entry.title}")
            if adb not in entities:
                entities.append(adb)
        return entities

    async def request_refresh(entities: list[str], launcher: str) -> None:
        command = refresh_command(launcher)
        await asyncio.gather(*(
            hass.services.async_call("androidtv", "adb_command",
                {"entity_id": adb, "command": command}, blocking=True)
            for adb in entities
        ))

    async def apply_wallpaper(call: ServiceCall) -> None:
        targets = call.data.get("device_ids", [])
        entries = [runtime.entries[device] for device in targets if device in runtime.entries] if targets else list(runtime.entries.values())
        if targets and len(entries) != len(set(targets)):
            raise HomeAssistantError("Unknown device ID")
        if not entries:
            raise HomeAssistantError("No PowerBackdrop devices configured")
        entities = adb_targets(entries) if call.data.get("refresh", False) else []
        filename = call.data["wallpaper"]
        # Validate all targets before changing any device.
        if filename != NONE:
            try:
                for resolution in {e.data[CONF_RESOLUTION] for e in entries}:
                    await hass.async_add_executor_job(jpeg_wallpaper, root, filename, resolution)
            except (ValueError, OSError) as exc:
                raise HomeAssistantError(f"Invalid wallpaper: {exc}") from exc
        for entry in entries:
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_WALLPAPER: filename})
        async_dispatcher_send(hass, REFRESH_SIGNAL)
        if entities:
            await request_refresh(entities, call.data.get("launcher", "auto"))

    async def refresh_provider(call: ServiceCall) -> None:
        targets = call.data.get("device_ids", []) or list(runtime.entries)
        entries = []
        for device in targets:
            entry = runtime.entries.get(device)
            if entry is None:
                raise HomeAssistantError(f"Unknown device: {device}")
            entries.append(entry)
        if not entries:
            raise HomeAssistantError("No PowerBackdrop devices configured")
        await request_refresh(adb_targets(entries), call.data.get("launcher", "auto"))

    targets = vol.Schema({vol.Optional("device_ids", default=[]): vol.All(cv.ensure_list, [cv.string])})
    launcher_option = {vol.Optional("launcher", default="auto"): vol.In(LAUNCHERS)}
    hass.services.async_register(DOMAIN, "refresh_library", refresh_library, schema=vol.Schema({}))
    hass.services.async_register(DOMAIN, "apply_wallpaper", apply_wallpaper,
        schema=targets.extend({vol.Required("wallpaper"): cv.string,
            vol.Optional("refresh", default=False): cv.boolean, **launcher_option}))
    hass.services.async_register(DOMAIN, "refresh_provider", refresh_provider,
        schema=targets.extend(launcher_option))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    runtime: Runtime = hass.data[DOMAIN]
    await runtime.scan()
    runtime.entries[entry.data[CONF_DEVICE_ID]] = entry
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    hass.data[DOMAIN].entries.pop(entry.data[CONF_DEVICE_ID], None)
    return True

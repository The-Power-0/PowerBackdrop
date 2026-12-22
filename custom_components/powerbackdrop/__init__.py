"""Manage one local image library and per-TV wallpaper assignments."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import logging
import json
import re

from aiohttp import web
import voluptuous as vol

from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (API_PATH, CONF_ADB_ENTITY, CONF_DEVICE_ID, CONF_RESOLUTION, CONF_TOKEN,
                    CONF_WALLPAPER, DOMAIN, HEADER_TOKEN, NONE, REFRESH_SIGNAL)
from .library import jpeg_wallpaper, scan_library, token_matches
from .launcher import LAUNCHERS, refresh_command
from .schedules import ScheduleManager
from .video import (VideoQueue, is_video, probe, safe_video, digest, effective_quality,
                    CONF_QUALITY, QUALITY_OPTIONS, tool_available, hevc_usable, playback_profile, rendition_key, requested_decoder, avc_safe_quality)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SELECT, Platform.BUTTON]


@dataclass
class Runtime:
    hass: HomeAssistant
    root: Path
    entries: dict[str, ConfigEntry] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    image_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    delivery: dict[str, dict] = field(default_factory=dict)
    refresh_status: dict[str, dict] = field(default_factory=dict)
    playback: dict[str, dict] = field(default_factory=dict)
    storage: dict[str, dict] = field(default_factory=dict)
    schedules: ScheduleManager = field(init=False)
    videos: VideoQueue = field(init=False)

    async def image_job(self, function, *args):
        # Decoding high-resolution photos can use significant memory. Bound
        # concurrent decoding across TV requests, thumbnail requests and uploads.
        async with self.image_slots:
            return await self.hass.async_add_executor_job(function, *args)

    async def scan_locked(self) -> None:
        self.names = await self.hass.async_add_executor_job(scan_library, self.root)
        async_dispatcher_send(self.hass, REFRESH_SIGNAL)

    async def scan(self) -> None:
        async with self.lock:
            await self.scan_locked()

    def get_targets(self, targets, *, allow_all=False) -> list[ConfigEntry]:
        if not isinstance(targets, list) or any(not isinstance(t, str) for t in targets):
            raise HomeAssistantError("Invalid TV selection")
        if not targets and allow_all:
            targets = list(self.entries)
        if not targets:
            raise HomeAssistantError("Choose at least one PowerBackdrop TV")
        if len(set(targets)) != len(targets) or any(t not in self.entries for t in targets):
            raise HomeAssistantError("Unknown or duplicate TV selection")
        return [self.entries[t] for t in targets]

    def can_refresh(self, entry) -> bool:
        adb = entry.data.get(CONF_ADB_ENTITY)
        return bool(adb and self.hass.services.has_service("androidtv", "adb_command"))

    async def request_refresh(self, entries, launcher="auto"):
        command = refresh_command(launcher)
        # Multiple entries may share an ADB entity: send the command once per entity.
        async def send(adb):
            try:
                await asyncio.wait_for(self.hass.services.async_call(
                    "androidtv", "adb_command", {"entity_id": adb, "command": command},
                    blocking=True), timeout=20)
                return "requested"
            except Exception as exc:
                _LOGGER.warning("Wallpaper refresh failed for %s: %s", adb, exc)
                return "failed"

        adbs = {e.data[CONF_ADB_ENTITY] for e in entries if self.can_refresh(e)}
        ordered = sorted(adbs)
        statuses = dict(zip(ordered, await asyncio.gather(*(send(a) for a in ordered))))
        result = []
        for entry in entries:
            device = entry.data[CONF_DEVICE_ID]
            status = statuses.get(entry.data.get(CONF_ADB_ENTITY), "unavailable")
            self.refresh_status[device] = {"status": status, "at": dt_util.utcnow().isoformat()}
            result.append({"device_id": device, "title": entry.title, "refresh": status})
        return result

    async def apply_locked(self, entries, filename, refresh=True, launcher="auto", strict=False, qualities=None):
        if not isinstance(filename, str):
            raise HomeAssistantError("Choose a wallpaper")
        if launcher not in LAUNCHERS:
            raise HomeAssistantError("Unknown launcher")
        if strict and refresh and any(not self.can_refresh(e) for e in entries):
            raise HomeAssistantError("Every selected TV needs an Android Debug Bridge entity")
        if filename != NONE:
            try:
                for resolution in {e.data[CONF_RESOLUTION] for e in entries}:
                    await self.image_job(jpeg_wallpaper, self.root, filename, resolution)
            except (ValueError, OSError) as exc:
                raise HomeAssistantError(f"Invalid wallpaper: {exc}") from exc
        # The first device fetch negotiates its codec. Do not pre-encode an
        # unused AVC rendition ahead of a hardware-capable HEVC client.
        if filename != NONE and filename not in self.names:
            await self.scan_locked()
        for entry in entries:
            data = {**entry.data, CONF_WALLPAPER: filename}
            if qualities is not None:
                data[CONF_QUALITY] = qualities[entry.data[CONF_DEVICE_ID]]
            self.hass.config_entries.async_update_entry(entry, data=data)
        async_dispatcher_send(self.hass, REFRESH_SIGNAL)
        if refresh and filename != NONE:
            return await self.request_refresh(entries, launcher)
        return [{"device_id": e.data[CONF_DEVICE_ID], "title": e.title, "refresh": "not_requested"}
                for e in entries]

    async def select(self, entry: ConfigEntry, filename: str) -> None:
        # Entity changes refresh automatically if the TV has ADB configured.
        async with self.lock:
            await self.apply_locked([entry], filename, refresh=True)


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
        stamp = dt_util.utcnow().isoformat()
        previous = self.runtime.delivery.get(device_id, {})
        if selected == NONE:
            self.runtime.delivery[device_id] = {**previous, "checked_at": stamp, "status": "no_selection"}
            return web.Response(status=404)
        try:
            image, etag = await self.runtime.image_job(
                jpeg_wallpaper, self.runtime.root, selected, entry.data[CONF_RESOLUTION]
            )
        except (ValueError, OSError):
            self.runtime.delivery[device_id] = {**previous, "checked_at": stamp, "status": "unavailable"}
            return web.Response(status=404)
        quoted = f'"{etag}"'
        headers = {"ETag": quoted, "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
        unchanged = request.headers.get("If-None-Match") == quoted
        latest = self.runtime.delivery.get(device_id, {})
        if latest.get("checked_at", "") <= stamp:
            self.runtime.delivery[device_id] = {
                "checked_at": stamp, "retrieved_at": stamp,
                "served_at": stamp if not unchanged else latest.get("served_at"),
                "wallpaper": selected, "status": "not_modified" if unchanged else "served",
            }
        if unchanged:
            return web.Response(status=304, headers=headers)
        return web.Response(body=image, content_type="image/jpeg", headers=headers)


class MediaView(WallpaperView):
    """V2 delivers a complete local video rendition, never a live stream."""
    url = "/api/powerbackdrop/v2/{device_id}/wallpaper"
    name = "api:powerbackdrop:media"

    def entry(self, request, device_id):
        entry = self.runtime.entries.get(device_id)
        if entry is None or not token_matches(entry.data[CONF_TOKEN], request.headers.get(HEADER_TOKEN, "")):
            raise web.HTTPUnauthorized(headers={"Cache-Control": "no-store"})
        return entry

    async def rendition(self, request, entry, name, requested):
        source = await self.runtime.hass.async_add_executor_job(safe_video, self.runtime.root, name)
        capability = requested_decoder(request.headers)["capability"]
        assignment = await self.runtime.hass.async_add_executor_job(
            rendition_key, source, f"{requested}|codec-v3|{capability}")
        level = 0
        # A stale downgrade must not affect a newly assigned source or quality.
        if request.headers.get("X-PowerBackdrop-Assignment") == assignment:
            level = {"1": 1, "2": 2}.get(request.headers.get("X-PowerBackdrop-Fallback"), 0)
        quality, codec = playback_profile(requested, capability, level)
        reason = ("Playback fallback requested" if level else
                  "Client reports AVC only" if capability == "avc" else
                  "HEVC decoder resolution limit" if quality != requested else "HEVC preferred")
        if codec == "hevc" and not await self.runtime.hass.async_add_executor_job(hevc_usable, self.runtime.root, source, quality):
            quality, codec = avc_safe_quality(quality), "avc"
            reason = "HEVC encoder unavailable"
        file, status = await self.runtime.videos.request(name, quality, codec)
        if codec == "hevc" and status == "failed":
            quality, codec = avc_safe_quality(quality), "avc"
            reason = "HEVC preparation failed"
            file, status = await self.runtime.videos.request(name, quality, codec)
        return file, status, quality, codec, assignment, level, reason

    async def get(self, request, device_id):
        entry = self.entry(request, device_id)
        info = requested_decoder(request.headers)
        # Config entries are persisted by HA. Write only when capabilities change.
        if entry.data.get("decoder_info") != info:
            self.runtime.hass.config_entries.async_update_entry(entry, data={**entry.data, "decoder_info": info})
        name = entry.data.get(CONF_WALLPAPER, NONE)
        quality = effective_quality(entry.data.get(CONF_QUALITY, "auto"), entry.data[CONF_RESOLUTION])
        if not is_video(name) or quality == "static":
            return await super().get(request, device_id)
        # Device changes and errors never make clients synchronously encode.
        try:
            file, status, actual, codec, assignment, level, reason = await self.rendition(request, entry, name, quality)
            if not file:
                self.runtime.delivery[device_id] = {"wallpaper": name, "status": status,
                    "checked_at": dt_util.utcnow().isoformat(), "quality": actual, "codec": codec, "fallback": level, "codec_reason": reason}
                return web.Response(status=202 if status == "processing" else 503,
                    headers={"Cache-Control": "no-store", "Retry-After": "5" if status == "processing" else "120"})
            sha = await self.runtime.hass.async_add_executor_job(digest, file)
        except (ValueError, OSError):
            return web.Response(status=404, headers={"Cache-Control": "no-store"})
        stamp = dt_util.utcnow().isoformat()
        quoted = f'"{sha}"'
        unchanged = request.headers.get("If-None-Match") == quoted
        self.runtime.delivery[device_id] = {"wallpaper": name, "status": "not_modified" if unchanged else "served",
            "checked_at": stamp, "retrieved_at": stamp, "served_at": stamp, "quality": actual, "codec": codec,
            "kind": "video", "revision": sha, "fallback": level, "codec_reason": reason}
        headers = {"ETag": quoted, "X-PowerBackdrop-SHA256": sha,
                   "X-PowerBackdrop-Quality": actual, "X-PowerBackdrop-Codec": codec,
                   "X-PowerBackdrop-Assignment": assignment, "X-PowerBackdrop-Fallback": str(level),
                   "Cache-Control": "private, no-cache",
                   "X-Content-Type-Options": "nosniff", "Content-Type": "video/mp4"}
        if unchanged:
            return web.Response(status=304, headers=headers)
        return web.FileResponse(file, headers=headers)


class PosterView(MediaView):
    url = "/api/powerbackdrop/v2/{device_id}/poster"
    name = "api:powerbackdrop:poster"

    async def get(self, request, device_id):
        entry = self.entry(request, device_id)
        name = entry.data.get(CONF_WALLPAPER, NONE)
        quality = effective_quality(entry.data.get(CONF_QUALITY, "auto"), entry.data[CONF_RESOLUTION])
        if not is_video(name) or quality == "static":
            return web.Response(status=409)
        try:
            file, _, _, _, _, _, _ = await self.rendition(request, entry, name, quality)
            if not file or await self.runtime.hass.async_add_executor_job(digest, file) != request.query.get("revision"):
                return web.Response(status=409)
            image, _ = await self.runtime.image_job(jpeg_wallpaper, self.runtime.root, name, "1080p")
        except (ValueError, OSError):
            return web.Response(status=404)
        return web.Response(body=image, content_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


class PlaybackView(MediaView):
    """Device-scoped, bounded diagnostic snapshots; never a playback command."""
    url = "/api/powerbackdrop/v2/{device_id}/playback"
    name = "api:powerbackdrop:playback"

    async def post(self, request, device_id):
        self.entry(request, device_id)
        if request.content_length is None or not 0 < request.content_length <= 2048:
            return web.Response(status=400)
        try:
            data = json.loads(await request.read())
            revision = data["revision"]
            if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
                raise ValueError()
            if data.get("state") not in ("playing", "stopped", "failed"):
                raise ValueError()
            result = {"revision": revision, "state": data["state"]}
            for key, limit in (("width", 4096), ("height", 4096), ("fps", 240),
                               ("rendered", 100000000), ("dropped", 100000000),
                               ("startup_ms", 120000), ("sample_ms", 86400000),
                               ("cpu_ms", 86400000), ("memory_kb", 4000000),
                               ("input_count", 1000000), ("input_avg_ms", 10000), ("input_max_ms", 10000)):
                value = data.get(key)
                if type(value) is not int or not 0 <= value <= limit:
                    raise ValueError()
                result[key] = value
            for key in ("decoder", "reason"):
                value = data.get(key, "")
                if not isinstance(value, str) or len(value) > 160 or any(ord(c) < 32 for c in value):
                    raise ValueError()
                result[key] = value
        except (ValueError, TypeError, KeyError):
            return web.Response(status=400)
        # Old snapshots are not shown as current when a newer rendition is served.
        if self.runtime.delivery.get(device_id, {}).get("revision") != revision:
            return web.Response(status=409)
        result["at"] = dt_util.utcnow().isoformat()
        self.runtime.playback[device_id] = result
        return web.Response(status=204)


class StorageView(MediaView):
    """Token-scoped storage snapshot from the plugin, independent of playback."""
    url = "/api/powerbackdrop/v2/{device_id}/storage"
    name = "api:powerbackdrop:storage"

    async def post(self, request, device_id):
        self.entry(request, device_id)
        if request.content_length is None or not 0 < request.content_length <= 1024:
            return web.Response(status=400)
        try:
            data = json.loads(await request.read())
            keys = ("cache_bytes", "cache_files", "total_bytes", "free_bytes")
            result = {key: data[key] for key in keys}
            if any(type(value) is not int or not 0 <= value <= 2**53 - 1 for value in result.values()):
                raise ValueError()
            if (not result["total_bytes"] or result["free_bytes"] > result["total_bytes"]
                    or result["cache_bytes"] > result["total_bytes"] or result["cache_files"] > 100000):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            return web.Response(status=400)
        result["at"] = dt_util.utcnow().isoformat()
        self.runtime.storage[device_id] = result
        return web.Response(status=204, headers={"Cache-Control": "no-store"})


class QualityView(MediaView):
    url = "/api/powerbackdrop/v2/{device_id}/quality"
    name = "api:powerbackdrop:quality"

    async def get(self, request, device_id):
        entry = self.entry(request, device_id)
        quality = entry.data.get(CONF_QUALITY, "auto")
        return self.json({"quality": quality, "effective": effective_quality(quality, entry.data[CONF_RESOLUTION])})

    # Configured device token scopes this setting to that one TV.
    async def post(self, request, device_id):
        entry = self.entry(request, device_id)
        quality = request.query.get("quality")
        if quality not in QUALITY_OPTIONS:
            return web.Response(status=400)
        async with self.runtime.lock:
            self.runtime.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_QUALITY: quality})
            async_dispatcher_send(self.runtime.hass, REFRESH_SIGNAL)
        return self.json({"quality": quality, "effective": effective_quality(quality, entry.data[CONF_RESOLUTION])})



async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    from .panel import async_register_manager
    local = hass.config.media_dirs.get("local")
    root = Path(local) / "powerbackdrop" if local else Path(hass.config.path("powerbackdrop", "wallpapers"))
    runtime = Runtime(hass, root)
    hass.data[DOMAIN] = runtime
    runtime.videos = VideoQueue(runtime)
    hass.http.register_view(WallpaperView(runtime))
    hass.http.register_view(MediaView(runtime))
    hass.http.register_view(PosterView(runtime))
    hass.http.register_view(QualityView(runtime))
    hass.http.register_view(PlaybackView(runtime))
    hass.http.register_view(StorageView(runtime))
    await runtime.scan()
    runtime.schedules = ScheduleManager(runtime)
    await runtime.schedules.async_start()
    await async_register_manager(runtime)

    async def refresh_library(_call: ServiceCall) -> None:
        await runtime.scan()

    async def apply_wallpaper(call: ServiceCall) -> None:
        async with runtime.lock:
            entries = runtime.get_targets(call.data.get("device_ids", []), allow_all=True)
            result = await runtime.apply_locked(entries, call.data["wallpaper"],
                call.data.get("refresh", False), call.data.get("launcher", "auto"), strict=True)
        if any(r["refresh"] == "failed" for r in result):
            raise HomeAssistantError("Wallpaper saved, but refresh failed for one or more TVs")

    async def refresh_provider(call: ServiceCall) -> None:
        async with runtime.lock:
            entries = runtime.get_targets(call.data.get("device_ids", []), allow_all=True)
            if any(not runtime.can_refresh(e) for e in entries):
                raise HomeAssistantError("Every selected TV needs an Android Debug Bridge entity")
            result = await runtime.request_refresh(entries, call.data.get("launcher", "auto"))
        if any(r["refresh"] == "failed" for r in result):
            raise HomeAssistantError("Refresh failed for one or more TVs")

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
    async with runtime.lock:
        await runtime.scan_locked()
        runtime.entries[entry.data[CONF_DEVICE_ID]] = entry
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    runtime = hass.data[DOMAIN]
    async with runtime.lock:
        device = entry.data[CONF_DEVICE_ID]
        runtime.entries.pop(device, None)
        runtime.delivery.pop(device, None)
        runtime.refresh_status.pop(device, None)
        runtime.playback.pop(device, None)
        runtime.storage.pop(device, None)
    return True


"""Admin-only management API and locally served Home Assistant custom panel."""
from pathlib import Path
import json
import os
import tempfile

from aiohttp import web
from homeassistant.components import frontend
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import CONF_DEVICE_ID, CONF_RESOLUTION, CONF_WALLPAPER, CONF_ADB_ENTITY, MAX_FILE_BYTES, NONE, REFRESH_SIGNAL
from .launcher import LAUNCHERS
from .library import upload_image, delete_image, image_metadata, thumbnail_jpeg, library_usage
from .video import (is_video, probe, safe_video, poster, MAX_VIDEO_BYTES, CONF_QUALITY,
                    QUALITY_OPTIONS, QUALITY_LABELS, effective_quality, tool_available, decoder_info)
from homeassistant.helpers.dispatcher import async_dispatcher_send

BASE = "/api/powerbackdrop/manage"
FRONTEND = "/powerbackdrop_assets"
MODULE_URL = f"{FRONTEND}/panel.js?v=0.6.4b1"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class SidebarPreference:
    """Persist a global sidebar preference without removing the recovery URL."""

    def __init__(self, hass):
        self.hass = hass
        self.store = Store(hass, 1, "powerbackdrop.sidebar")
        self.hidden = False

    async def load(self):
        data = await self.store.async_load()
        self.hidden = bool(data and data.get("hidden") is True)

    def register(self, *, update=False):
        # A title-less custom panel remains routable at /powerbackdrop but is
        # excluded from HA's sidebar. update=True replaces only our own panel.
        frontend.async_register_built_in_panel(
            self.hass, component_name="custom", frontend_url_path="powerbackdrop",
            sidebar_title=None if self.hidden else "PowerBackdrop",
            sidebar_icon=None if self.hidden else "mdi:wallpaper",
            config={"_panel_custom": {"name": "powerbackdrop-panel", "module_url": MODULE_URL,
                                      "embed_iframe": False, "trust_external": False}},
            require_admin=True, config_panel_domain="powerbackdrop", update=update,
        )

    async def set_hidden(self, hidden):
        if type(hidden) is not bool:
            raise ValueError("Invalid sidebar visibility")
        if self.hidden == hidden:
            return
        await self.store.async_save({"hidden": hidden})
        self.hidden = hidden
        self.register(update=True)


async def async_register_manager(runtime):
    hass = runtime.hass
    # Only the JS component is exposed statically. Uploaded images are never
    # placed under /local or served anonymously by the manager.
    await hass.http.async_register_static_paths([
        StaticPathConfig(f"{FRONTEND}/panel.js", str(Path(__file__).parent / "frontend" / "panel.js"), False),
        StaticPathConfig(f"{FRONTEND}/panel.css", str(Path(__file__).parent / "frontend" / "panel.css"), False),
    ])
    sidebar = SidebarPreference(hass)
    await sidebar.load()
    hass.http.register_view(ManagerView(runtime, sidebar))
    hass.http.register_view(UploadView(runtime))
    hass.http.register_view(ThumbnailView(runtime))
    # Home Assistant loads the same versioned ES module for Lovelace and the
    # custom panel, so the card works without a HACS dashboard resource entry.
    frontend.add_extra_js_url(hass, MODULE_URL)
    sidebar.register()


class AdminView(HomeAssistantView):
    requires_auth = True

    def __init__(self, runtime):
        self.runtime = runtime

    @staticmethod
    def require_admin(request):
        user = request.get("hass_user")
        if not user or not user.is_admin:
            raise web.HTTPForbidden(text="PowerBackdrop management requires an administrator")

    def result(self, data, status=200):
        return self.json(data, status, headers=NO_STORE)

    def error(self, error, status=400):
        return self.result({"message": str(error)}, status)


class ManagerView(AdminView):
    url = BASE
    name = "api:powerbackdrop:manage"

    def __init__(self, runtime, sidebar=None):
        super().__init__(runtime)
        self.sidebar = sidebar

    def encoding_state(self):
        videos = self.runtime.videos
        return videos.snapshot() if hasattr(videos, "snapshot") else {"video_queue": len(videos.jobs),
                                                                      "transcodes": [], "preparations": []}

    def staged_devices(self, entries, qualities):
        ids = {e.data[CONF_DEVICE_ID] for e in entries}
        if not isinstance(qualities, dict) or set(qualities) != ids or any(
                not isinstance(v, str) or v not in QUALITY_OPTIONS for v in qualities.values()):
            raise ValueError("Choose a valid quality for every selected TV")
        return {e.data[CONF_DEVICE_ID]: {"quality": qualities[e.data[CONF_DEVICE_ID]],
                "resolution": e.data[CONF_RESOLUTION], "decoder": decoder_info(e)["capability"]}
                for e in entries}

    async def get(self, request):
        self.require_admin(request)
        runtime = self.runtime
        if request.query.get("progress") == "1":
            # Frequent dashboard polling must not scan/probe the media library.
            return self.result(self.encoding_state())
        images = await runtime.hass.async_add_executor_job(image_metadata, runtime.root)
        usage = await runtime.hass.async_add_executor_job(library_usage, runtime.root, images)
        devices = []
        for id_, entry in runtime.entries.items():
            adb_entity = entry.data.get(CONF_ADB_ENTITY)
            state = runtime.hass.states.get(adb_entity) if adb_entity else None
            devices.append({
                "id": id_, "title": entry.title, "resolution": entry.data[CONF_RESOLUTION],
                "wallpaper": entry.data.get(CONF_WALLPAPER, NONE),
                "quality": entry.data.get(CONF_QUALITY, "auto"),
                "effective_quality": effective_quality(entry.data.get(CONF_QUALITY, "auto"), entry.data[CONF_RESOLUTION]),
                "adb": bool(runtime.can_refresh(entry)), "adb_state": state.state if state else None,
                "decoder_info": decoder_info(entry),
                "delivery": runtime.delivery.get(id_, {}), "refresh": runtime.refresh_status.get(id_, {}),
                "playback": getattr(runtime, "playback", {}).get(id_, {}),
                "storage": getattr(runtime, "storage", {}).get(id_, {}),
            })
        return self.result({
            "images": images, "library_usage": usage, "devices": devices, "schedules": runtime.schedules.rules,
            "time_zone": runtime.hass.config.time_zone,
            "sidebar_hidden": self.sidebar.hidden if self.sidebar else False,
            "quality_options": QUALITY_LABELS,
            "video_available": await runtime.hass.async_add_executor_job(tool_available),
            **self.encoding_state(),
        })

    async def post(self, request):
        self.require_admin(request)
        runtime = self.runtime
        try:
            # Limit metadata requests independently of the streaming image endpoint.
            body = bytearray()
            async for chunk in request.content.iter_chunked(8192):
                if len(body) + len(chunk) > 65536:
                    return self.error("Management request is too large", 413)
                body.extend(chunk)
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError("Invalid management request")
            action = data.get("action")
            async with runtime.lock:
                if action == "sidebar_visibility":
                    if self.sidebar is None:
                        raise ValueError("Sidebar preferences unavailable")
                    await self.sidebar.set_hidden(data.get("hidden"))
                    return self.result({"sidebar_hidden": self.sidebar.hidden})
                if action == "rescan":
                    await runtime.scan_locked()
                    return self.result({"ok": True})
                if action == "transcode":
                    entries = runtime.get_targets(data.get("device_ids"))
                    name = data.get("wallpaper")
                    if not is_video(name):
                        raise ValueError("Select a video wallpaper to transcode")
                    devices = self.staged_devices(entries, data.get("qualities"))
                    batch = await runtime.videos.prepare(name, devices)
                    return self.result({"preparation": batch}, 202 if batch["status"] == "processing" else 200)
                if action == "apply":
                    entries = runtime.get_targets(data.get("device_ids"))
                    refresh = data.get("refresh", True)
                    if type(refresh) is not bool:
                        raise ValueError("Invalid refresh option")
                    name = data.get("wallpaper")
                    launcher = data.get("launcher", "powerlauncher")
                    if "qualities" in data:
                        qualities = data["qualities"]
                        devices = self.staged_devices(entries, qualities)
                        if is_video(name) and any(effective_quality(d["quality"], d["resolution"]) != "static"
                                                  for d in devices.values()):
                            await runtime.videos.verify_prepared(data.get("preparation_id"), name, devices)
                        result = await runtime.apply_locked(entries, name, refresh, launcher, qualities=qualities)
                    else:
                        # Older API users and existing automation paths retain their behavior.
                        result = await runtime.apply_locked(entries, name, refresh, launcher)
                    return self.result({"devices": result})
                if action == "quality":
                    entries = runtime.get_targets(data.get("device_ids"))
                    quality = data.get("quality")
                    if quality not in QUALITY_OPTIONS:
                        raise ValueError("Unknown video quality")
                    for entry in entries:
                        runtime.hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_QUALITY: quality})
                    async_dispatcher_send(runtime.hass, REFRESH_SIGNAL)
                    return self.result({"devices": await runtime.request_refresh(entries, "powerlauncher")})
                if action == "refresh":
                    entries = runtime.get_targets(data.get("device_ids"))
                    launcher = data.get("launcher", "powerlauncher")
                    if launcher not in LAUNCHERS:
                        raise ValueError("Invalid launcher")
                    return self.result({"devices": await runtime.request_refresh(entries, launcher)})
                if action == "delete":
                    name = data.get("name")
                    if any(e.data.get(CONF_WALLPAPER) == name for e in runtime.hass.config_entries.async_entries("powerbackdrop")):
                        raise ValueError("This wallpaper is assigned to a TV. Apply a different image first.")
                    if any(name in s["images"] for s in runtime.schedules.rules):
                        raise ValueError("This wallpaper is used by a schedule. Edit or remove the schedule first.")
                    if any(record.get("wallpaper") == name and key in runtime.videos.jobs
                           for key, record in getattr(runtime.videos, "records", {}).items()):
                        raise ValueError("This wallpaper is being transcoded; wait for encoding to finish")
                    await runtime.hass.async_add_executor_job(delete_image, runtime.root, name)
                    # Do not show obsolete ready preparations for deleted media.
                    for key, batch in list(getattr(runtime.videos, "preparations", {}).items()):
                        if batch.get("wallpaper") == name:
                            runtime.videos.preparations.pop(key, None)
                    for key, record in list(getattr(runtime.videos, "records", {}).items()):
                        if record.get("wallpaper") == name:
                            runtime.videos.records.pop(key, None)
                            getattr(runtime.videos, "errors", {}).pop(key, None)
                    await runtime.scan_locked()
                    return self.result({"ok": True})
                if action == "schedule_save":
                    await runtime.scan_locked()
                    rule = await runtime.schedules.put(data)
                    return self.result({"schedule": rule})
                if action == "schedule_delete":
                    await runtime.schedules.remove(data.get("id"))
                    return self.result({"ok": True})
                raise ValueError("Unknown management action")
        except (ValueError, HomeAssistantError, OSError, UnicodeError) as exc:
            return self.error(exc)


class UploadView(AdminView):
    url = BASE + "/upload"
    name = "api:powerbackdrop:upload"

    def __init__(self, runtime):
        super().__init__(runtime)
        import asyncio
        self._upload_slots = asyncio.Semaphore(2)

    async def post(self, request):
        self.require_admin(request)
        async with self._upload_slots:
            return await self._receive(request)

    async def _receive(self, request):
        name = request.query.get("name", "")
        if is_video(name):
            return await self._receive_video(request, name)
        if request.content_length is not None and request.content_length > MAX_FILE_BYTES:
            return self.error("Image exceeds the 32 MiB limit", 413)
        data = bytearray()
        async for chunk in request.content.iter_chunked(128 * 1024):
            if len(data) + len(chunk) > MAX_FILE_BYTES:
                return self.error("Image exceeds the 32 MiB limit", 413)
            data.extend(chunk)
        try:
            async with self.runtime.lock:
                await self.runtime.image_job(upload_image, self.runtime.root, name, bytes(data))
                await self.runtime.scan_locked()
            return self.result({"name": name}, 201)
        except (ValueError, OSError) as exc:
            return self.error(exc)


    async def _receive_video(self, request, name):
        # Validate filename before accepting bytes. Temp files remain hidden and
        # uploads are streamed rather than accumulating hundreds of MB in RAM.
        if (not name or name.startswith(".") or Path(name).name != name
                or any(c in name for c in "/\\") or name != name.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in name)
                or len(name.encode("utf-8")) > 240):
            return self.error("Invalid video filename")
        if request.content_length and request.content_length > MAX_VIDEO_BYTES:
            return self.error("Video exceeds 256 MiB", 413)
        runtime = self.runtime
        def open_temp():
            fd, path = tempfile.mkstemp(prefix=".upload-", suffix=Path(name).suffix.lower(), dir=runtime.root)
            return os.fdopen(fd, "wb"), Path(path)
        handle, temp = await runtime.hass.async_add_executor_job(open_temp)
        total = 0
        try:
            async for chunk in request.content.iter_chunked(256 * 1024):
                total += len(chunk)
                if total > MAX_VIDEO_BYTES:
                    return self.error("Video exceeds 256 MiB", 413)
                await runtime.hass.async_add_executor_job(handle.write, chunk)
            await runtime.hass.async_add_executor_job(handle.close)
            # Validate actual video stream and poster before publication.
            await runtime.image_job(probe, temp)
            await runtime.image_job(poster, temp, (480, 270))
            async with runtime.lock:
                await runtime.hass.async_add_executor_job(os.link, temp, runtime.root / name)
                await runtime.scan_locked()
            return self.result({"name": name}, 201)
        except (ValueError, OSError) as exc:
            return self.error(exc)
        finally:
            if not handle.closed:
                await runtime.hass.async_add_executor_job(handle.close)
            await runtime.hass.async_add_executor_job(temp.unlink, True)


class ThumbnailView(AdminView):
    url = BASE + "/thumbnail"
    name = "api:powerbackdrop:thumbnail"

    async def get(self, request):
        self.require_admin(request)
        try:
            image = await self.runtime.image_job(
                thumbnail_jpeg, self.runtime.root, request.query.get("name", ""),
                request.query.get("preview") == "1")
        except (ValueError, OSError):
            raise web.HTTPNotFound()
        return web.Response(body=image, content_type="image/jpeg", headers=NO_STORE)


"""Admin-only management API and locally served Home Assistant custom panel."""
from pathlib import Path
import json

from aiohttp import web
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_DEVICE_ID, CONF_RESOLUTION, CONF_WALLPAPER, CONF_ADB_ENTITY, MAX_FILE_BYTES, NONE
from .launcher import LAUNCHERS
from .library import upload_image, delete_image, image_metadata, thumbnail_jpeg

BASE = "/api/powerbackdrop/manage"
FRONTEND = "/powerbackdrop_assets"
NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


async def async_register_manager(runtime):
    hass = runtime.hass
    # Only the JS component is exposed statically. Uploaded images are never
    # placed under /local or served anonymously by the manager.
    await hass.http.async_register_static_paths([
        StaticPathConfig(f"{FRONTEND}/panel.js", str(Path(__file__).parent / "frontend" / "panel.js"), False),
        StaticPathConfig(f"{FRONTEND}/panel.css", str(Path(__file__).parent / "frontend" / "panel.css"), False),
    ])
    hass.http.register_view(ManagerView(runtime))
    hass.http.register_view(UploadView(runtime))
    hass.http.register_view(ThumbnailView(runtime))
    # Home Assistant loads the same versioned ES module for Lovelace and the
    # custom panel, so the card works without a HACS dashboard resource entry.
    module_url = f"{FRONTEND}/panel.js?v=0.2.1b1"
    frontend.add_extra_js_url(hass, module_url)
    await panel_custom.async_register_panel(
        hass, frontend_url_path="powerbackdrop", webcomponent_name="powerbackdrop-panel",
        sidebar_title="PowerBackdrop", sidebar_icon="mdi:wallpaper",
        module_url=module_url, require_admin=True,
        config_panel_domain="powerbackdrop",
    )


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

    async def get(self, request):
        self.require_admin(request)
        runtime = self.runtime
        images = await runtime.hass.async_add_executor_job(image_metadata, runtime.root)
        devices = []
        for id_, entry in runtime.entries.items():
            adb_entity = entry.data.get(CONF_ADB_ENTITY)
            state = runtime.hass.states.get(adb_entity) if adb_entity else None
            devices.append({
                "id": id_, "title": entry.title, "resolution": entry.data[CONF_RESOLUTION],
                "wallpaper": entry.data.get(CONF_WALLPAPER, NONE),
                "adb": bool(runtime.can_refresh(entry)), "adb_state": state.state if state else None,
                "delivery": runtime.delivery.get(id_, {}), "refresh": runtime.refresh_status.get(id_, {}),
            })
        return self.result({
            "images": images, "devices": devices, "schedules": runtime.schedules.rules,
            "time_zone": runtime.hass.config.time_zone,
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
                if action == "rescan":
                    await runtime.scan_locked()
                    return self.result({"ok": True})
                if action == "apply":
                    entries = runtime.get_targets(data.get("device_ids"))
                    refresh = data.get("refresh", True)
                    if type(refresh) is not bool:
                        raise ValueError("Invalid refresh option")
                    result = await runtime.apply_locked(entries, data.get("wallpaper"), refresh,
                                                       data.get("launcher", "powerlauncher"))
                    return self.result({"devices": result})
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
                    await runtime.hass.async_add_executor_job(delete_image, runtime.root, name)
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

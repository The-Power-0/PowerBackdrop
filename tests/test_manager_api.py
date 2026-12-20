"""Exercise the real management view methods with HA boundary stubs."""
import asyncio
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock, Mock
from aiohttp import web

package = sys.modules.setdefault("powerbackdrop", types.ModuleType("powerbackdrop"))
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop")]


class View:
    def json(self, data, status=200, headers=None):
        return web.json_response(data, status=status, headers=headers)


class HAError(Exception):
    pass


http = types.ModuleType("homeassistant.components.http")
http.HomeAssistantView = View
http.StaticPathConfig = lambda url_path,path,cache_headers: SimpleNamespace(url_path=url_path,path=path,cache_headers=cache_headers)
components = types.ModuleType("homeassistant.components")
components.panel_custom = SimpleNamespace(async_register_panel=AsyncMock())
components.frontend = SimpleNamespace(add_extra_js_url=Mock())
exceptions = types.ModuleType("homeassistant.exceptions")
exceptions.HomeAssistantError = HAError
with patch.dict(sys.modules, {"homeassistant": types.ModuleType("homeassistant"),
                             "homeassistant.components": components, "homeassistant.components.http": http,
                             "homeassistant.exceptions": exceptions}):
    from powerbackdrop.panel import ManagerView, UploadView, ThumbnailView, async_register_manager


def request(user=None, body=b"", query=None):
    class Stream:
        async def iter_chunked(self, size):
            for start in range(0, len(body), size):
                yield body[start:start+size]
    return SimpleNamespace(get=lambda k, default=None: user if k == "hass_user" else default,
                           content_length=len(body), content=Stream(), query=query or {})


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.entry = SimpleNamespace(title="Game Room", data={"device_id":"game", "resolution":"1080p",
            "wallpaper":"Winter.png", "token":"SECRET-NOT-FOR-MANAGER", "adb_entity":"media_player.game"})
        hass = SimpleNamespace(async_add_executor_job=lambda fn,*args: asyncio.to_thread(fn,*args),
            states=SimpleNamespace(get=lambda _:None), config=SimpleNamespace(time_zone="America/New_York"),
            config_entries=SimpleNamespace(async_entries=lambda _: [self.entry]))
        self.runtime = SimpleNamespace(hass=hass, root=self.root, entries={"game":self.entry},
            lock=asyncio.Lock(), delivery={}, refresh_status={}, schedules=SimpleNamespace(rules=[]),
            can_refresh=lambda _:True, scan_locked=AsyncMock(), apply_locked=AsyncMock(return_value=[]),
            get_targets=lambda ids:[self.entry] if ids == ["game"] else (_ for _ in ()).throw(HAError("Unknown TV")))
        self.admin = SimpleNamespace(is_admin=True)

    async def test_card_and_sidebar_share_one_versioned_module(self):
        runtime = SimpleNamespace(hass=SimpleNamespace(http=SimpleNamespace(
            async_register_static_paths=AsyncMock(), register_view=Mock())))
        await async_register_manager(runtime)
        components.frontend.add_extra_js_url.assert_called_once_with(
            runtime.hass, "/powerbackdrop_assets/panel.js?v=0.2.1b1")
        args = components.panel_custom.async_register_panel.await_args.kwargs
        self.assertEqual(args["module_url"], "/powerbackdrop_assets/panel.js?v=0.2.1b1")
        self.assertTrue(args["require_admin"])
        self.assertEqual(runtime.hass.http.register_view.call_count, 3)

    async def test_all_management_endpoints_require_admin(self):
        for user in (None,SimpleNamespace(is_admin=False)):
            for view,method in ((ManagerView(self.runtime),"get"),(ManagerView(self.runtime),"post"),
                                (UploadView(self.runtime),"post"),(ThumbnailView(self.runtime),"get")):
                with self.subTest(view=type(view).__name__,method=method), self.assertRaises(web.HTTPForbidden):
                    await getattr(view,method)(request(user))

    async def test_device_data_never_exposes_token(self):
        response=await ManagerView(self.runtime).get(request(self.admin))
        self.assertEqual(response.status,200)
        self.assertNotIn("SECRET-NOT-FOR-MANAGER",response.text)
        self.assertNotIn('"token"',response.text)
        self.assertEqual(json.loads(response.text)["devices"][0]["id"],"game")
        self.assertEqual(response.headers["Cache-Control"],"no-store")

    async def test_apply_requires_explicit_targets_and_valid_refresh(self):
        view=ManagerView(self.runtime)
        for data in ({"action":"apply","wallpaper":"Winter.png","device_ids":[]},
                     {"action":"apply","wallpaper":"Winter.png","device_ids":["game"],"refresh":"true"}):
            response=await view.post(request(self.admin,json.dumps(data).encode()))
            self.assertEqual(response.status,400)
        self.runtime.apply_locked.assert_not_awaited()
        data={"action":"apply","wallpaper":"Winter.png","device_ids":["game"],"refresh":True}
        response=await view.post(request(self.admin,json.dumps(data).encode()))
        self.assertEqual(response.status,200)
        self.runtime.apply_locked.assert_awaited_once_with([self.entry],"Winter.png",True,"powerlauncher")

    async def test_delete_protects_active_and_scheduled_wallpaper(self):
        view=ManagerView(self.runtime)
        (self.root / "Winter.png").write_bytes(b"test")
        self.runtime.schedules.rules=[{"images":["Snow.png"]}]
        (self.root / "Snow.png").write_bytes(b"test")
        for name in ("Winter.png","Snow.png"):
            response=await view.post(request(self.admin,json.dumps({"action":"delete","name":name}).encode()))
            self.assertEqual(response.status,400)
            self.assertTrue((self.root / name).exists())

    async def test_invalid_json_does_not_mutate_library(self):
        response=await ManagerView(self.runtime).post(request(self.admin,b"{not json"))
        self.assertEqual(response.status,400)
        self.runtime.scan_locked.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()

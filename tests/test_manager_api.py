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
components.frontend = SimpleNamespace(add_extra_js_url=Mock(), async_register_built_in_panel=Mock())
exceptions = types.ModuleType("homeassistant.exceptions")
exceptions.HomeAssistantError = HAError
storage = types.ModuleType("homeassistant.helpers.storage")
class FakeStore:
    values = {}
    def __init__(self, hass, version, key):
        self.key = key
    async def async_load(self):
        return self.values.get(self.key)
    async def async_save(self, value):
        self.values[self.key] = value
storage.Store = FakeStore
dispatcher = types.ModuleType("homeassistant.helpers.dispatcher")
dispatcher.async_dispatcher_send = Mock()
with patch.dict(sys.modules, {"homeassistant": types.ModuleType("homeassistant"),
                             "homeassistant.components": components, "homeassistant.components.http": http,
                             "homeassistant.exceptions": exceptions,
                             "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
                             "homeassistant.helpers.storage": storage, "homeassistant.helpers.dispatcher": dispatcher}):
    from powerbackdrop.panel import ManagerView, UploadView, ThumbnailView, async_register_manager, SidebarPreference


def request(user=None, body=b"", query=None):
    class Stream:
        async def iter_chunked(self, size):
            for start in range(0, len(body), size):
                yield body[start:start+size]
    return SimpleNamespace(get=lambda k, default=None: user if k == "hass_user" else default,
                           content_length=len(body), content=Stream(), query=query or {})


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeStore.values.clear()
        components.frontend.async_register_built_in_panel.reset_mock()
        components.frontend.add_extra_js_url.reset_mock()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.entry = SimpleNamespace(title="Game Room", data={"device_id":"game", "resolution":"1080p",
            "wallpaper":"Winter.png", "token":"SECRET-NOT-FOR-MANAGER", "adb_entity":"media_player.game"})
        hass = SimpleNamespace(async_add_executor_job=lambda fn,*args: asyncio.to_thread(fn,*args),
            states=SimpleNamespace(get=lambda _:None), config=SimpleNamespace(time_zone="America/New_York"),
            config_entries=SimpleNamespace(async_entries=lambda _: [self.entry], async_update_entry=Mock(side_effect=lambda entry, data:setattr(entry,"data",data))))
        self.runtime = SimpleNamespace(hass=hass, root=self.root, entries={"game":self.entry},
            lock=asyncio.Lock(), delivery={}, refresh_status={}, storage={}, schedules=SimpleNamespace(rules=[]),
            videos=SimpleNamespace(jobs={}), request_refresh=AsyncMock(return_value=[]),
            can_refresh=lambda _:True, scan_locked=AsyncMock(), apply_locked=AsyncMock(return_value=[]),
            get_targets=lambda ids:[self.entry] if ids == ["game"] else (_ for _ in ()).throw(HAError("Unknown TV")))
        self.admin = SimpleNamespace(is_admin=True)

    async def test_card_and_sidebar_share_one_versioned_module(self):
        runtime = SimpleNamespace(hass=SimpleNamespace(http=SimpleNamespace(
            async_register_static_paths=AsyncMock(), register_view=Mock())))
        await async_register_manager(runtime)
        components.frontend.add_extra_js_url.assert_called_once_with(
            runtime.hass, "/powerbackdrop_assets/panel.js?v=0.6.4b1")
        args = components.frontend.async_register_built_in_panel.call_args.kwargs
        self.assertEqual(args["config"]["_panel_custom"]["module_url"], "/powerbackdrop_assets/panel.js?v=0.6.4b1")
        self.assertTrue(args["require_admin"])
        self.assertEqual(runtime.hass.http.register_view.call_count, 3)

    async def test_sidebar_visibility_persists_and_keeps_route(self):
        sidebar=SidebarPreference(self.runtime.hass)
        await sidebar.load()
        self.assertFalse(sidebar.hidden)
        view=ManagerView(self.runtime,sidebar)
        for user in (None,SimpleNamespace(is_admin=False)):
            with self.assertRaises(web.HTTPForbidden):
                await view.post(request(user,b'{"action":"sidebar_visibility","hidden":true}'))
        bad=await view.post(request(self.admin,b'{"action":"sidebar_visibility","hidden":"true"}'))
        self.assertEqual(bad.status,400)
        response=await view.post(request(self.admin,b'{"action":"sidebar_visibility","hidden":true}'))
        self.assertEqual(json.loads(response.text),{"sidebar_hidden":True})
        args=components.frontend.async_register_built_in_panel.call_args.kwargs
        self.assertIsNone(args["sidebar_title"])
        self.assertEqual(args["frontend_url_path"],"powerbackdrop")
        self.assertTrue(args["require_admin"])
        self.assertTrue(args["update"])
        restarted=SidebarPreference(self.runtime.hass)
        await restarted.load()
        self.assertTrue(restarted.hidden)
        restarted.register()
        self.assertIsNone(components.frontend.async_register_built_in_panel.call_args.kwargs["sidebar_title"])
        await restarted.set_hidden(False)
        self.assertEqual(components.frontend.async_register_built_in_panel.call_args.kwargs["sidebar_title"],"PowerBackdrop")
        self.assertFalse(FakeStore.values["powerbackdrop.sidebar"]["hidden"])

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

    async def test_library_and_device_storage_in_admin_model(self):
        (self.root / "Free.png").write_bytes(b"abc")
        self.runtime.storage["game"]={"cache_bytes":1234,"cache_files":2,
            "total_bytes":100000,"free_bytes":50000,"at":"2026-12-22T12:00:00Z"}
        model=json.loads((await ManagerView(self.runtime).get(request(self.admin))).text)
        self.assertEqual(model["library_usage"]["original_bytes"],3)
        self.assertEqual(model["library_usage"]["total_bytes"],3)
        self.assertEqual(model["devices"][0]["storage"]["cache_bytes"],1234)
        self.runtime.videos.records={"key":{"wallpaper":"Free.png"}}
        self.runtime.videos.preparations={"batch":{"wallpaper":"Free.png"}}
        result=await ManagerView(self.runtime).post(request(self.admin,b'{"action":"delete","name":"Free.png"}'))
        self.assertEqual(result.status,200)
        self.assertFalse((self.root / "Free.png").exists())
        self.assertEqual(self.runtime.videos.records,{})
        self.assertEqual(self.runtime.videos.preparations,{})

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

    async def test_transcode_and_staged_apply_do_not_mutate_before_ready(self):
        view=ManagerView(self.runtime)
        self.runtime.videos.prepare=AsyncMock(return_value={"id":"batch","status":"processing"})
        self.runtime.videos.verify_prepared=AsyncMock(side_effect=ValueError("Renditions are not ready"))
        data={"wallpaper":"Loop.mp4","device_ids":["game"],"qualities":{"game":"ultra"}}
        response=await view.post(request(self.admin,json.dumps({**data,"action":"transcode"}).encode()))
        self.assertEqual(response.status,202)
        self.runtime.videos.prepare.assert_awaited_once_with("Loop.mp4",{"game":{"quality":"ultra","resolution":"1080p","decoder":None}})
        self.runtime.hass.config_entries.async_update_entry.assert_not_called()
        self.runtime.request_refresh.assert_not_awaited()
        self.runtime.apply_locked.assert_not_awaited()
        response=await view.post(request(self.admin,json.dumps({**data,"action":"apply","preparation_id":"batch"}).encode()))
        self.assertEqual(response.status,400)
        self.runtime.apply_locked.assert_not_awaited()
        self.runtime.videos.verify_prepared.side_effect=None
        response=await view.post(request(self.admin,json.dumps({**data,"action":"apply","preparation_id":"batch"}).encode()))
        self.assertEqual(response.status,200)
        self.runtime.apply_locked.assert_awaited_once_with([self.entry],"Loop.mp4",True,"powerlauncher",qualities={"game":"ultra"})
        invalid=await view.post(request(self.admin,json.dumps({**data,"action":"transcode","qualities":{"other":"ultra"}}).encode()))
        self.assertEqual(invalid.status,400)

    async def test_progress_poll_skips_library_scan(self):
        view=ManagerView(self.runtime)
        self.runtime.videos.snapshot=lambda:{"video_queue":1,"transcodes":[{"status":"encoding","percent":41}],"preparations":[]}
        with patch("powerbackdrop.panel.image_metadata",side_effect=AssertionError("Unexpected library scan")):
            response=await view.get(request(self.admin,query={"progress":"1"}))
        self.assertEqual(json.loads(response.text)["transcodes"][0]["percent"],41)
        with self.assertRaises(web.HTTPForbidden):
            await view.get(request(None,query={"progress":"1"}))

    async def test_quality_is_device_scoped(self):
        view=ManagerView(self.runtime)
        bad={"action":"quality","device_ids":["game"],"quality":"invalid"}
        response=await view.post(request(self.admin,json.dumps(bad).encode()))
        self.assertEqual(response.status,400)
        good={**bad,"quality":"balanced"}
        response=await view.post(request(self.admin,json.dumps(good).encode()))
        self.assertEqual(response.status,200)
        self.assertEqual(self.entry.data["video_quality"],"balanced")
        self.runtime.request_refresh.assert_awaited_once_with([self.entry],"powerlauncher")
        self.runtime.request_refresh.reset_mock()
        response=await view.post(request(self.admin,json.dumps({**good,"quality":"4k_60"}).encode()))
        self.assertEqual(response.status,200)
        self.assertEqual(self.entry.data["video_quality"],"4k_60")
        response=await view.get(request(self.admin))
        model=json.loads(response.text)
        self.assertEqual(len(model["quality_options"]),16)
        self.assertEqual(model["quality_options"]["4k_60"],"4K / 60 FPS (experimental)")
        self.assertEqual(model["devices"][0]["effective_quality"],"ultra")
        self.entry.data["resolution"]="4K"
        response=await view.get(request(self.admin))
        self.assertEqual(json.loads(response.text)["devices"][0]["effective_quality"],"4k_60")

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


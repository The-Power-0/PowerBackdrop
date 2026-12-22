"""Exercise authenticated rendition negotiation and bounded playback reports."""
import asyncio
import datetime
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from aiohttp import web

root = Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop"
package = sys.modules.setdefault("powerbackdrop", types.ModuleType("powerbackdrop"))
package.__path__ = [str(root)]
stub = lambda **fields: types.SimpleNamespace(**fields)
modules = {
    "voluptuous": stub(),
    "homeassistant": stub(),
    "homeassistant.components": stub(),
    "homeassistant.components.http": stub(HomeAssistantView=object),
    "homeassistant.config_entries": stub(ConfigEntry=object),
    "homeassistant.const": stub(Platform=stub(SELECT="select",BUTTON="button")),
    "homeassistant.core": stub(HomeAssistant=object,ServiceCall=object),
    "homeassistant.exceptions": stub(HomeAssistantError=ValueError),
    "homeassistant.helpers": stub(config_validation=stub()),
    "homeassistant.helpers.dispatcher": stub(async_dispatcher_send=lambda *_: None),
    "homeassistant.util": stub(dt=stub(utcnow=lambda:datetime.datetime.now(datetime.timezone.utc))),
    "powerbackdrop.schedules": stub(ScheduleManager=object),
}
spec = importlib.util.spec_from_file_location("powerbackdrop.playback_api_test",root/"__init__.py")
api = importlib.util.module_from_spec(spec)
api.__package__ = "powerbackdrop"
sys.modules[spec.name] = api
with patch.dict(sys.modules, modules):
    spec.loader.exec_module(api)

class PlaybackApi(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)
        self.source=path/"video.mp4"
        self.source.write_bytes(b"test")
        self.entry=stub(data={"device_id":"tv","token":"secret-secret-secret-secret-secret","wallpaper":"video.mp4","resolution":"4K","video_quality":"4k_60"})
        self.runtime=stub(root=path,entries={"tv":self.entry},delivery={},playback={},storage={},
            hass=stub(async_add_executor_job=lambda fn,*args:asyncio.to_thread(fn,*args)),
            videos=stub(request=AsyncMock(return_value=(self.source,"ready"))))
        self.view=api.MediaView(self.runtime)
    async def test_compatible_default_and_stale_downgrade(self):
        with patch.object(api,"hevc_usable",return_value=True):
            _,_,quality,codec,assignment,level,_=await self.view.rendition(stub(headers={}),self.entry,self.source.name,"4k_60")
            self.assertEqual((quality,codec,level),("maximum","avc",0))
            _,_,quality,codec,assignment,level,_=await self.view.rendition(stub(headers={"X-PowerBackdrop-Decoder":"hevc4k60"}),self.entry,self.source.name,"4k_60")
            self.assertEqual((quality,codec,level),("4k_60","hevc",0))
            h={"X-PowerBackdrop-Decoder":"hevc4k60","X-PowerBackdrop-Assignment":assignment,"X-PowerBackdrop-Fallback":"1"}
            _,_,quality,codec,_,level,_=await self.view.rendition(stub(headers=h),self.entry,self.source.name,"4k_60")
            self.assertEqual((quality,codec,level),("ultra","hevc",1))
            _,_,quality,codec,_,level,_=await self.view.rendition(stub(headers=h),self.entry,self.source.name,"maximum")
            self.assertEqual((quality,codec,level),("maximum","hevc",0))
    async def test_missing_or_failed_encoder_falls_back(self):
        h=stub(headers={"X-PowerBackdrop-Decoder":"hevc4k60"})
        with patch.object(api,"hevc_usable",return_value=False):
            result=await self.view.rendition(h,self.entry,self.source.name,"4k_60")
            self.assertEqual(result[2:4],("maximum","avc"))
        with patch.object(api,"hevc_usable",return_value=True):
            self.runtime.videos.request.side_effect=[(None,"failed"),(self.source,"ready")]
            result=await self.view.rendition(h,self.entry,self.source.name,"4k_60")
            self.assertEqual(result[2:4],("maximum","avc"))
    async def test_persisted_decoder_profile(self):
        from unittest.mock import Mock
        self.runtime.hass.config_entries=stub(async_update_entry=Mock(side_effect=lambda e, data: setattr(e,"data",data)))
        self.runtime.entries["tv"]=self.entry
        self.entry.data["wallpaper"]="(None)"
        headers={"X-PowerBackdrop-Token":self.entry.data["token"],"X-PowerBackdrop-Decoder":"hevc4k60",
                 "X-PowerBackdrop-Model":"AFTMA08C15","X-PowerBackdrop-Decoder-Source":"fire_tv_model"}
        with patch.object(api.WallpaperView,"get",new=AsyncMock(return_value=web.Response(status=200))):
            await self.view.get(stub(headers=headers),"tv")
            await self.view.get(stub(headers=headers),"tv")
        self.runtime.hass.config_entries.async_update_entry.assert_called_once()
        self.assertEqual(api.requested_decoder(headers),self.entry.data["decoder_info"])
        from powerbackdrop.video import decoder_info
        self.assertEqual(decoder_info(stub(data=dict(self.entry.data)))["capability"],"hevc4k60")
    async def test_snapshot_auth_stale_revision_and_size(self):
        view=api.PlaybackView(self.runtime)
        sha="a"*64
        data={"revision":sha,"state":"playing","decoder":"test","reason":"",
              **dict.fromkeys(("width","height","fps","rendered","dropped","startup_ms","sample_ms","cpu_ms","memory_kb","input_count","input_avg_ms","input_max_ms"),0)}
        self.runtime.delivery["tv"]={"revision":sha}
        def request(token,payload,length=None):
            raw=json.dumps(payload).encode()
            return stub(headers={"X-PowerBackdrop-Token":token},content_length=len(raw) if length is None else length,read=AsyncMock(return_value=raw))
        with self.assertRaises(web.HTTPUnauthorized):
            await view.post(request("wrong",data),"tv")
        self.assertEqual((await view.post(request("secret-secret-secret-secret-secret",data),"tv")).status,204)
        self.assertEqual(self.runtime.playback["tv"]["state"],"playing")
        self.assertEqual((await view.post(request("secret-secret-secret-secret-secret",{**data,"revision":"b"*64}),"tv")).status,409)
        self.assertEqual((await view.post(request("secret-secret-secret-secret-secret",{**data,"fps":999}),"tv")).status,400)
        self.assertEqual((await view.post(request("secret-secret-secret-secret-secret",data,2049),"tv")).status,400)


    async def test_storage_report_authenticated_and_bounded(self):
        view=api.StorageView(self.runtime)
        good={"cache_bytes":20,"cache_files":2,"total_bytes":1000,"free_bytes":500}
        self.runtime.entries["other"]=stub(data={"token":"other-secret-token-123456789012345"})
        def request(data, token=None, length=None):
            raw=json.dumps(data).encode()
            return stub(headers={"X-PowerBackdrop-Token":token or self.entry.data["token"]},
                        content_length=len(raw) if length is None else length,read=AsyncMock(return_value=raw))
        with self.assertRaises(web.HTTPUnauthorized):
            await view.post(request(good),"other")
        result=await view.post(request(good),"tv")
        self.assertEqual(result.status,204)
        self.assertEqual(self.runtime.storage["tv"]["cache_bytes"],20)
        self.assertIn("at",self.runtime.storage["tv"])
        for invalid in ({**good,"free_bytes":1001},{**good,"cache_bytes":-1},
                        {**good,"cache_files":True},{**good,"total_bytes":0},[],{}):
            self.assertEqual((await view.post(request(invalid),"tv")).status,400)
        self.assertEqual((await view.post(request(good,length=1025),"tv")).status,400)
        self.assertEqual(self.runtime.storage["tv"]["cache_bytes"],20)

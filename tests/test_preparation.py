"""Real FFmpeg progress, preflight validation, deduplication and cache reuse."""
import asyncio
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

base = Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop"
package = sys.modules.setdefault("powerbackdrop", types.ModuleType("powerbackdrop"))
package.__path__ = [str(base)]
from powerbackdrop import video

class ProgressTests(unittest.TestCase):
    def test_machine_readable_progress(self):
        fields=video.progress_fields({"out_time_us":"2500000","frame":"150","fps":"42.2","speed":"0.5x","total_size":"1024"},10)
        self.assertEqual(fields,{"percent":25.0,"encoded_seconds":2.5,"duration":10,"frame":150,"fps":42.2,"speed":.5,"bytes":1024,"eta_seconds":15})
        self.assertEqual(video.progress_fields({"out_time_ms":"20000000"},10)["percent"],99)
        self.assertEqual(video.progress_fields({"out_time_us":"N/A","speed":"nanx","fps":"inf"},10)["percent"],0)
        self.assertIsNone(video.progress_fields({"speed":"N/A"},10)["eta_seconds"])

@unittest.skipUnless(video.tool_available(),"FFmpeg required")
class PreparationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"loop.mp4"
        await asyncio.to_thread(subprocess.run,["ffmpeg","-y","-v","error","-f","lavfi","-i",
            "testsrc2=size=640x360:rate=60","-t","1","-c:v","libx264","-threads","2",str(self.source)],check=True)
        self.runtime=SimpleNamespace(root=self.root,hass=SimpleNamespace(async_add_executor_job=lambda fn,*args:asyncio.to_thread(fn,*args)))
        self.queue=video.VideoQueue(self.runtime)
        self.devices={"game":{"quality":"ultra","resolution":"1080p","decoder":"avc"},
                      "bedroom":{"quality":"4k_60","resolution":"1080p","decoder":"avc"},
                      "static":{"quality":"static","resolution":"4K","decoder":"avc"}}

    async def test_actual_progress_and_validated_cache(self):
        key=video.rendition_key(self.source,"ultra")
        seen=[]
        out=await asyncio.to_thread(video.encode,self.root,self.source.name,"ultra",key,"avc",seen.append)
        self.assertTrue(out.is_file())
        self.assertTrue(any(0<record.get("percent",0)<100 and record.get("frame",0)>0 for record in seen))
        self.assertEqual(seen[-1]["status"],"validating")
        self.assertEqual(video.probe(out)["fps"],60)

    async def test_prepare_dedupes_waits_then_reuses_cache(self):
        batch=await self.queue.prepare(self.source.name,self.devices)
        self.assertEqual(batch["status"],"processing")
        self.assertEqual(len(batch["jobs"]),1)
        self.assertEqual(batch["jobs"][0]["quality"],"ultra")
        self.assertEqual(set(batch["jobs"][0]["device_ids"]),{"game","bedroom"})
        self.assertEqual(len(self.queue.jobs),1)
        with self.assertRaisesRegex(ValueError,"not ready"):
            await self.queue.verify_prepared(batch["id"],self.source.name,self.devices)
        await asyncio.gather(*list(self.queue.jobs.values()))
        state=self.queue.snapshot()
        self.assertEqual(state["video_queue"],0)
        self.assertEqual(state["preparations"][0]["status"],"ready")
        self.assertEqual(state["preparations"][0]["percent"],100)
        await self.queue.verify_prepared(batch["id"],self.source.name,self.devices)
        repeated=await self.queue.prepare(self.source.name,self.devices)
        self.assertEqual(repeated["id"],batch["id"])
        self.assertTrue(repeated["jobs"][0]["cached"])
        self.assertEqual(len(self.queue.jobs),0)
        changed={**self.devices,"game":{**self.devices["game"],"quality":"balanced"}}
        with self.assertRaisesRegex(ValueError,"changed"):
            await self.queue.verify_prepared(batch["id"],self.source.name,changed)
        video.existing(self.root,batch["jobs"][0]["key"]).unlink()
        with self.assertRaisesRegex(ValueError,"not ready"):
            await self.queue.verify_prepared(batch["id"],self.source.name,self.devices)
        self.assertEqual(self.queue.snapshot()["preparations"][0]["status"],"failed")

    async def test_unknown_client_prepares_both_possible_codecs(self):
        devices={"living":{"quality":"4k_60","resolution":"4K","decoder":None}}
        with patch.object(video,"hevc_available",return_value=True):
            plan=await asyncio.to_thread(video.preparation_plan,self.root,self.source.name,devices)
        self.assertEqual({(s["quality"],s["codec"]) for s in plan["specs"].values()},{("4k_60","avc"),("4k_60","hevc")})
        devices["living"]["decoder"]="hevc4k60"
        with patch.object(video,"hevc_available",return_value=True):
            plan=await asyncio.to_thread(video.preparation_plan,self.root,self.source.name,devices)
        self.assertEqual({s["codec"] for s in plan["specs"].values()},{"hevc"})

    async def test_failed_encoding_can_be_retried(self):
        with patch.object(video,"encode",side_effect=ValueError("test encode error")):
            batch=await self.queue.prepare(self.source.name,self.devices)
            await asyncio.gather(*list(self.queue.jobs.values()))
        state=self.queue.snapshot()["preparations"][0]
        self.assertEqual(state["status"],"failed")
        self.assertIn("test encode error",state["jobs"][0]["error"])
        retry=await self.queue.prepare(self.source.name,self.devices)
        self.assertEqual(retry["status"],"processing")
        await asyncio.gather(*list(self.queue.jobs.values()))
        self.assertEqual(self.queue.snapshot()["preparations"][0]["status"],"ready")

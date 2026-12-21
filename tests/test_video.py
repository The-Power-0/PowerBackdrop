"""Real finite-media conversion and cache contract checks."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from io import BytesIO
import json
import subprocess
import shutil
from unittest.mock import patch
from PIL import Image

base = Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop"
package = types.ModuleType("powerbackdrop")
package.__path__ = [str(base)]
sys.modules.setdefault("powerbackdrop", package)
from powerbackdrop.video import (effective_quality, safe_video, probe, encode, digest,
                                 rendition_key, existing, tool_available, PROFILES, QUALITY_LABELS, QUALITY_OPTIONS, hevc_available, playback_profile, hevc_copy_eligible, hevc_usable, preparation_plan)
from powerbackdrop.library import scan_library, jpeg_wallpaper, image_metadata, thumbnail_jpeg

class QualityTests(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(effective_quality("auto", "1080p"), "performance")
        self.assertEqual(effective_quality("auto", "4K"), "high")
        self.assertEqual(effective_quality("maximum", "1080p"), "high")
        with self.assertRaises(ValueError): effective_quality("bogus", "4K")

    def test_negotiated_codec_and_fallback_are_bounded(self):
        self.assertEqual(playback_profile("4k_60", "hevc4k60", 0), ("4k_60", "hevc"))
        self.assertEqual(playback_profile("ultra", "hevc1080p60", 0), ("ultra", "hevc"))
        self.assertEqual(playback_profile("4k_60", "hevc1080p60", 0), ("ultra", "hevc"))
        self.assertEqual(playback_profile("ultra", "avc", 0), ("ultra", "avc"))
        self.assertEqual(playback_profile("4k_60", "avc", 0), ("maximum", "avc"))
        self.assertEqual(playback_profile("4k_60", None, 0), ("4k_60", "hevc"))
        self.assertEqual(playback_profile("4k_60", "hevc4k60", 1), ("ultra", "hevc"))
        self.assertEqual(playback_profile("4k_60", "hevc4k60", 2), ("high", "avc"))
        for quality, (w,h,fps,bitrate) in PROFILES.items():
            previous=(w,h,fps)
            for step in (1,2):
                target,codec=playback_profile(quality,"hevc4k60",step)
                nw,nh,nfps,_=PROFILES[target]
                self.assertTrue(nw<=previous[0] and nh<=previous[1] and nfps<=previous[2],(quality,step,target))
                previous=(nw,nh,nfps)

    def test_all_custom_combinations_and_legacy_settings(self):
        expected={(h,fps) for h in (720,1080,2160) for fps in (24,30,45,60)}
        actual={(height,fps) for _,height,fps,_ in PROFILES.values() if fps != 15}
        self.assertEqual(actual,expected)
        self.assertEqual(len(QUALITY_OPTIONS),16)
        self.assertEqual(set(QUALITY_LABELS),set(QUALITY_OPTIONS))
        for key,(w,h,fps,rate) in PROFILES.items():
            self.assertEqual(effective_quality(key,"4K"),key)
            effective=effective_quality(key,"1080p")
            self.assertEqual(PROFILES[effective][1:3],(min(h,1080),fps))
        self.assertEqual(PROFILES["balanced"],(1280,720,24,1500))
        self.assertEqual(PROFILES["high"],(1920,1080,30,3000))
        self.assertEqual(PROFILES["ultra"],(1920,1080,60,6000))
        self.assertEqual(PROFILES["maximum"],(3840,2160,30,12000))

@unittest.skipUnless(tool_available(), "FFmpeg required")
class VideoTests(unittest.TestCase):
    def test_real_conversion_and_poster(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "snow.mp4"
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "lavfi",
                "-i", "testsrc2=size=960x540:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
                "-t", "2", "-c:v", "libx264", "-threads", "2", "-c:a", "aac", str(source)], check=True)
            self.assertEqual(scan_library(root), ["snow.mp4"])
            self.assertEqual(image_metadata(root)[0]["kind"], "video")
            self.assertEqual(probe(source)["duration"], 2)
            key = rendition_key(source, "ultra_low")
            out = encode(root, source.name, "ultra_low", key)
            self.assertEqual(existing(root, key), out)
            self.assertEqual(len(digest(out)), 64)
            self.assertEqual(probe(out)["fps"], 15)
            self.assertLessEqual(probe(out)["height"], 480)
            info = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)]))
            self.assertEqual(len(info["streams"]), 1)
            self.assertEqual(info["streams"][0]["codec_name"], "h264")
            self.assertEqual(info["streams"][0]["pix_fmt"], "yuv420p")
            image, sha = jpeg_wallpaper(root, source.name, "1080p")
            self.assertEqual(Image.open(BytesIO(image)).format, "JPEG")
            self.assertEqual(len(sha), 64)
            self.assertLessEqual(Image.open(BytesIO(thumbnail_jpeg(root, source.name))).width, 480)
            self.assertNotEqual(key, rendition_key(source, "performance"))

    def test_custom_high_frame_rate_and_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"short4k.mp4"
            subprocess.run([shutil.which("ffmpeg"),"-v","error","-y","-f","lavfi",
                "-i","testsrc2=size=3840x2160:rate=60","-t","0.4","-c:v","libx264",
                "-preset","ultrafast","-threads","2",str(source)],check=True)
            keys=set()
            for quality,w,h,fps in (("720p_45",1280,720,45),("1080p_45",1920,1080,45),("4k_60",3840,2160,60)):
                key=rendition_key(source,quality)
                self.assertNotIn(key,keys)
                keys.add(key)
                out=encode(root,source.name,quality,key)
                metadata=probe(out)
                self.assertEqual((metadata["width"],metadata["height"],metadata["fps"]),(w,h,fps))
                self.assertEqual(existing(root,key),out)
            # High target limits never inflate low-frame-rate/low-resolution sources.
            smaller=encode(root,source.name,"720p_30",rendition_key(source,"720p_30"))
            out=encode(smaller.parent,smaller.name,"4k_60",rendition_key(smaller,"4k_60"))
            metadata=probe(out)
            self.assertEqual((metadata["width"],metadata["height"],metadata["fps"]),(1280,720,30))

    @unittest.skipUnless(hevc_available(), "Optional libx265 unavailable")
    def test_real_optimized_60fps_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"snow4k.mp4"
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi",
                "-i","testsrc2=size=3840x2160:rate=60","-t","0.5","-c:v","libx264",
                "-preset","ultrafast","-threads","2",str(source)],check=True)
            for quality,w,h,level in (("ultra",1920,1080,123),("4k_60",3840,2160,153)):
                with self.subTest(quality=quality):
                    key=rendition_key(source,quality,"hevc")
                    self.assertNotEqual(key,rendition_key(source,quality))
                    target=encode(root,source.name,quality,key,"hevc")
                    info=probe(target)
                    self.assertEqual((info["width"],info["height"],info["fps"]),(w,h,60))
                    self.assertEqual((info["codec"],info["pixel_format"],info["profile"],info["level"]),
                        ("hevc","yuv420p","Main",level))
                    stream=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",str(target)]))["streams"]
                    self.assertEqual(len(stream),1)
                    self.assertEqual(stream[0]["codec_tag_string"],"hvc1")
                    self.assertEqual(stream[0]["has_b_frames"],0)
                    self.assertEqual(existing(root,key),target)

    @unittest.skipUnless(hevc_available(), "Optional libx265 unavailable")
    def test_compatible_4k60_hevc_remux_is_lossless_even_without_encoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/"original.mp4"
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",
                "color=c=blue:size=3840x2160:rate=60","-f","lavfi","-i","sine=frequency=440",
                "-t","0.25","-c:v","libx265","-preset","ultrafast","-pix_fmt","yuv420p",
                "-x265-params","pools=2:frame-threads=1:level-idc=5.1:log-level=error",
                "-c:a","aac",str(source)],check=True)
            original=probe(source)
            self.assertTrue(hevc_copy_eligible(original,"4k_60"),original)
            self.assertFalse(hevc_copy_eligible(original,"ultra"))
            self.assertFalse(hevc_copy_eligible(original,"maximum"))
            self.assertFalse(hevc_copy_eligible({**original,"profile":"Main 10","pixel_format":"yuv420p10le"},"4k_60"))
            self.assertFalse(hevc_copy_eligible({**original,"bitrate":20_000_000},"4k_60"))
            self.assertFalse(hevc_copy_eligible({**original,"rotation":True},"4k_60"))
            self.assertFalse(hevc_copy_eligible({**original,"level":156},"4k_60"))
            source_hash=digest(source)
            reports=[]
            with patch("powerbackdrop.video.hevc_available",return_value=False):
                self.assertTrue(hevc_usable(root,source,"4k_60"))
                self.assertFalse(hevc_usable(root,source,"ultra"))
                plan=preparation_plan(root,source.name,{"living":{"quality":"4k_60","resolution":"4K","decoder":"hevc4k60"}})
                self.assertEqual([item["codec"] for item in plan["specs"].values()],["hevc"])
                key=rendition_key(source,"4k_60","hevc")
                out=encode(root,source.name,"4k_60",key,"hevc",reports.append)
            self.assertEqual([r["method"] for r in reports if "method" in r],["copy"])
            self.assertEqual(digest(source),source_hash)
            self.assertEqual(existing(root,key),out)
            info=probe(out)
            self.assertEqual((info["width"],info["height"],info["fps"]),(3840,2160,60))
            streams=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",str(out)]))["streams"]
            self.assertEqual(len(streams),1)
            self.assertEqual(streams[0]["codec_tag_string"],"hvc1")
            # Verify compressed video payloads, not just metadata: identical
            # packet hashes establish that the source was not recompressed.
            def packet_hashes(path):
                packets=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
                    "-show_packets","-show_data_hash","sha256","-show_entries","packet=data_hash","-of","json",str(path)]))
                return [p["data_hash"] for p in packets["packets"]]
            self.assertEqual(packet_hashes(source),packet_hashes(out))

    def test_gif_and_invalid_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gif = root / "demo.gif"
            frames = [Image.new("RGB", (320, 180), color) for color in ("red", "blue")]
            frames[0].save(gif, save_all=True, append_images=frames[1:], duration=500, loop=0)
            out = encode(root, gif.name, "performance", rendition_key(gif, "performance"))
            self.assertGreater(out.stat().st_size, 0)
            (root/"bad.mp4").write_bytes(b"not media")
            with self.assertRaises(ValueError): probe(root/"bad.mp4")
            (root/"link.mp4").symlink_to(out)
            for name in ("../bad.mp4", "link.mp4", "/etc/passwd"):
                with self.assertRaises(ValueError): safe_video(root, name)

if __name__ == "__main__":
    unittest.main()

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
from PIL import Image

base = Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop"
package = types.ModuleType("powerbackdrop")
package.__path__ = [str(base)]
sys.modules.setdefault("powerbackdrop", package)
from powerbackdrop.video import (effective_quality, safe_video, probe, encode, digest,
                                 rendition_key, existing, tool_available)
from powerbackdrop.library import scan_library, jpeg_wallpaper, image_metadata, thumbnail_jpeg

class QualityTests(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(effective_quality("auto", "1080p"), "performance")
        self.assertEqual(effective_quality("auto", "4K"), "high")
        self.assertEqual(effective_quality("maximum", "1080p"), "high")
        with self.assertRaises(ValueError): effective_quality("bogus", "4K")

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

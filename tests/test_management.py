"""Management library and schedule regression tests, independent of HA."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from io import BytesIO
from datetime import datetime, timezone
from PIL import Image

package = sys.modules.setdefault("powerbackdrop", types.ModuleType("powerbackdrop"))
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop")]
from powerbackdrop.library import upload_image, delete_image, thumbnail_jpeg, image_metadata, library_usage
from powerbackdrop.schedule_rules import clean_schedule, is_due, season_days


def image_bytes(fmt="PNG", size=(1200, 800)):
    buffer = BytesIO()
    Image.new("RGB", size, (6, 33, 91)).save(buffer, fmt)
    return buffer.getvalue()


class ManagementLibraryTests(unittest.TestCase):
    def test_upload_thumbnail_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = image_bytes()
            upload_image(root, "Winter.png", raw)
            self.assertEqual((root / "Winter.png").read_bytes(), raw)
            self.assertEqual([i["name"] for i in image_metadata(root)], ["Winter.png"])
            with Image.open(BytesIO(thumbnail_jpeg(root, "Winter.png"))) as img:
                self.assertEqual(img.format, "JPEG")
                self.assertLessEqual(img.width, 480)
                self.assertLessEqual(img.height, 270)
            with Image.open(BytesIO(thumbnail_jpeg(root, "Winter.png", True))) as img:
                self.assertLessEqual(img.width, 1280)
            with self.assertRaises(ValueError):
                upload_image(root, "Winter.png", raw)
            self.assertEqual((root / "Winter.png").read_bytes(), raw)
            delete_image(root, "Winter.png")
            self.assertEqual(list(root.iterdir()), [])

    def test_library_usage_and_delete_only_matching_renditions(self):
        from powerbackdrop.video import rendition_key
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "Loop.mp4"
            source.write_bytes(b"original")
            other = root / "Other.mp4"
            other.write_bytes(b"other")
            cache = root / ".powerbackdrop-cache"
            cache.mkdir()
            avc = cache / (rendition_key(source, "high", "avc") + ".mp4")
            hevc = cache / (rendition_key(source, "ultra", "hevc") + ".mp4")
            keep = cache / (rendition_key(other, "high", "hevc") + ".mp4")
            for file, count in ((avc, 10), (hevc, 20), (keep, 30)):
                file.write_bytes(b"x" * count)
            (cache / ".encode-example.mp4").write_bytes(b"x" * 4)
            (root / ".upload-example").write_bytes(b"x" * 3)
            (cache / ("f"*64 + ".mp4")).symlink_to(keep)
            usage = library_usage(root, [{"size": 8}, {"size": 5}])
            self.assertEqual((usage["original_bytes"], usage["rendition_bytes"], usage["temporary_bytes"], usage["total_bytes"]), (13, 60, 7, 80))
            delete_image(root, source.name)
            self.assertFalse(source.exists())
            self.assertFalse(avc.exists())
            self.assertFalse(hevc.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(other.exists())
            self.assertEqual(library_usage(root, [{"size": 5}])["total_bytes"], 42)

    def test_malformed_or_unsafe_uploads_do_not_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("../escape.png", ".secret.png", "a/b.png", "a\\b.png", "a\x00.png", "wrong.jpg", "x.svg"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    upload_image(root, name, image_bytes())
            with self.assertRaises(ValueError):
                upload_image(root, "broken.png", b"not an image")
            self.assertEqual(list(root.iterdir()), [])

    def test_upload_does_not_follow_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "private.txt"
            target.write_bytes(b"untouched")
            (root / "link.png").symlink_to(target)
            with self.assertRaises(ValueError):
                upload_image(root, "link.png", image_bytes())
            with self.assertRaises(ValueError):
                delete_image(root, "link.png")
            self.assertEqual(target.read_bytes(), b"untouched")


class ScheduleTests(unittest.TestCase):
    def make_rule(self, **kwargs):
        data = {"title": "Seasonal", "device_ids": ["game"], "images": ["Winter.png", "Snow.png"],
                "mode": "daily", "time": "08:00", **kwargs}
        return clean_schedule(data, {"game", "bedroom"}, {"Winter.png", "Snow.png"}, [])

    def test_daily_catchup_once_and_interval(self):
        rule = self.make_rule()
        now = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        self.assertTrue(is_due(rule, now))
        self.assertFalse(is_due(rule, now.replace(hour=7)))
        rule["last_run"] = now.isoformat()
        self.assertFalse(is_due(rule, now.replace(hour=10)))
        self.assertTrue(is_due(rule, now.replace(day=21)))
        interval = self.make_rule(mode="interval", minutes=60)
        interval["last_run"] = now.isoformat()
        self.assertFalse(is_due(interval, now.replace(minute=59)))
        self.assertTrue(is_due(interval, now.replace(hour=10)))

    def test_wrapping_season_and_conflict(self):
        rule = self.make_rule(season_start="12-01", season_end="01-06")
        self.assertTrue(is_due(rule, datetime(2026, 12, 25, 9, tzinfo=timezone.utc)))
        self.assertTrue(is_due(rule, datetime(2027, 1, 5, 9, tzinfo=timezone.utc)))
        self.assertFalse(is_due(rule, datetime(2027, 1, 7, 9, tzinfo=timezone.utc)))
        self.assertEqual(len(season_days("02-29", "02-29")), 1)
        data = {**rule, "id": None, "title": "Conflicting"}
        with self.assertRaisesRegex(ValueError, "Conflicts"):
            clean_schedule(data, {"game"}, {"Winter.png", "Snow.png"}, [rule])
        data.update(season_start="06-01", season_end="08-31")
        self.assertTrue(clean_schedule(data, {"game"}, {"Winter.png", "Snow.png"}, [rule]))
        data.update(season_start="12-01", season_end="12-31", enabled=False)
        self.assertFalse(clean_schedule(data, {"game"}, {"Winter.png", "Snow.png"}, [rule])["enabled"])

    def test_invalid_schedule_rejected(self):
        for changes in ({"minutes": 1}, {"time": "25:00"}, {"images": ["missing.png"]},
                        {"device_ids": ["unknown"]}, {"season_start": "12-01"},
                        {"enabled": "false"}, {"launcher": "arbitrary command"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.make_rule(**changes)


if __name__ == "__main__":
    unittest.main()

"""Exercise isolated library helpers without importing Home Assistant."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from io import BytesIO
from PIL import Image

base = Path(__file__).resolve().parents[1] / "custom_components" / "powerbackdrop"
package = types.ModuleType("powerbackdrop")
package.__path__ = [str(base)]
sys.modules["powerbackdrop"] = package
from powerbackdrop.library import scan_library, safe_image, jpeg_wallpaper, valid_device_id, valid_token, token_matches


from powerbackdrop.launcher import refresh_command, POWERLAUNCHER, ARC


class LauncherTests(unittest.TestCase):
    def test_fixed_refresh_commands(self):
        self.assertEqual(refresh_command("powerlauncher"), POWERLAUNCHER)
        self.assertEqual(refresh_command("arc"), ARC)
        self.assertIn(POWERLAUNCHER, refresh_command("auto"))
        self.assertIn(ARC, refresh_command("auto"))
        self.assertIn("pm path com.power.powerlauncher", refresh_command("auto"))
        with self.assertRaises(ValueError):
            refresh_command("not-a-launcher")


class LibraryTests(unittest.TestCase):
    def test_scan_and_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.new("RGBA", (2500, 1400), (4, 17, 80, 255)).save(root / "Winter.png")
            (root / "other.txt").write_text("not an image")
            self.assertEqual(scan_library(root), ["Winter.png"])
            raw, key = jpeg_wallpaper(root, "Winter.png", "1080p")
            self.assertEqual(len(key), 64)
            with Image.open(BytesIO(raw)) as img:
                self.assertEqual(img.format, "JPEG")
                self.assertLessEqual(img.width, 1920)
                self.assertLessEqual(img.height, 1080)
            self.assertEqual(jpeg_wallpaper(root, "Winter.png", "1080p"), (raw, key))

    def test_path_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fake.jpg").write_bytes(b"no")
            (root / "link.jpg").symlink_to(root / "fake.jpg")
            for name in ("../fake.jpg", "/etc/passwd", "link.jpg", ".secret.jpg"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    safe_image(root, name)
            with self.assertRaises(ValueError):
                jpeg_wallpaper(root, "fake.jpg", "1080p")

    def test_auth_and_device_id(self):
        self.assertTrue(valid_device_id("living_room"))
        self.assertFalse(valid_device_id("../unsafe"))
        self.assertTrue(valid_token("x" * 32))
        self.assertTrue(token_matches("x" * 32, "x" * 32))
        self.assertFalse(token_matches("x" * 32, "y" * 32))
        self.assertFalse(token_matches("x" * 32, ""))


if __name__ == "__main__":
    unittest.main()

"""Pure filesystem helpers. Never expose arbitrary paths to network clients."""
from __future__ import annotations

import hashlib
from io import BytesIO
from functools import lru_cache
from pathlib import Path
import re
import secrets
import shutil
import stat as stat_module

from PIL import Image, ImageOps, UnidentifiedImageError

from .const import MAX_FILE_BYTES, RESOLUTIONS
from .video import is_video, safe_video, poster, probe, PROFILES, rendition_key

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
DEVICE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}\Z")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")


def valid_device_id(value: str) -> bool:
    return bool(DEVICE_RE.fullmatch(value))


def valid_token(value: str) -> bool:
    return bool(TOKEN_RE.fullmatch(value))


def token_matches(expected: str, candidate: str) -> bool:
    return valid_token(candidate) and secrets.compare_digest(expected, candidate)


def safe_image(root: Path, filename: str) -> Path:
    """Only regular images directly within the shared library, no symlinks."""
    if not filename or Path(filename).name != filename or filename.startswith("."):
        raise ValueError("Invalid image name")
    path = root / filename
    if path.suffix.lower() not in IMAGE_EXTENSIONS or path.is_symlink():
        raise ValueError("Invalid image type")
    if path.resolve().parent != root.resolve() or not path.is_file():
        raise ValueError("Image unavailable")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Image exceeds size limit")
    return path


def scan_library(root: Path) -> list[str]:
    root.mkdir(parents=True, exist_ok=True)
    results = []
    for path in root.iterdir():
        try:
            (safe_video if is_video(path.name) else safe_image)(root, path.name)
        except (ValueError, OSError):
            continue
        results.append(path.name)
    return sorted(results, key=str.casefold)


def jpeg_wallpaper(root: Path, name: str, resolution: str) -> tuple[bytes, str]:
    """Validate and cap image dimensions; strip EXIF and encode JPEG."""
    if is_video(name):
        data = poster(safe_video(root, name), RESOLUTIONS[resolution])
        return data, hashlib.sha256(data).hexdigest()
    path = safe_image(root, name)
    stat = path.stat()
    return _encode_cached(path, resolution, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=4)
def _encode_cached(path: Path, resolution: str, modified_ns: int, file_size: int) -> tuple[bytes, str]:
    """Bound the number of cached optimized images; encode only on change."""
    with path.open("rb") as source:
        content = source.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("Image exceeds size limit")
    try:
        with Image.open(BytesIO(content)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Unsupported image")
            if source.width * source.height > 40_000_000:
                raise ValueError("Image exceeds pixel limit")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail(RESOLUTIONS[resolution], Image.Resampling.LANCZOS)
            out = BytesIO()
            image.save(out, format="JPEG", quality=90, optimize=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid image") from exc
    data = out.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def validate_upload_name(name: str) -> str:
    """Reject unsafe names and require a supported image extension."""
    if (not isinstance(name, str) or not name or len(name.encode("utf-8")) > 240
            or name.startswith(".") or name != name.strip()
            or any(c in name for c in "/\\") or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or Path(name).suffix.lower() not in IMAGE_EXTENSIONS):
        raise ValueError("Choose a valid JPEG, PNG or WebP filename")
    return name


def upload_image(root: Path, name: str, content: bytes) -> None:
    """Validate a single static image and atomically publish without overwriting."""
    import os
    import tempfile

    validate_upload_name(name)
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError("Image must be between 1 byte and 32 MiB")
    formats = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
    try:
        with Image.open(BytesIO(content)) as source:
            if source.format != formats[Path(name).suffix.lower()]:
                raise ValueError("Image content does not match its filename extension")
            if source.width * source.height > 40_000_000:
                raise ValueError("Image exceeds the 40 million pixel limit")
            if getattr(source, "is_animated", False):
                raise ValueError("Animated images are not supported yet")
            source.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or damaged image") from exc
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    if path.exists() or path.is_symlink():
        raise ValueError("An image with that name already exists")
    # A temp file in the same directory plus hard-link publication avoids a
    # race with another upload or an external filesystem writer.
    fd, temporary = tempfile.mkstemp(prefix=".upload-", dir=root)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise ValueError("An image with that name already exists") from exc
    finally:
        Path(temporary).unlink(missing_ok=True)


def delete_image(root: Path, name: str) -> None:
    if is_video(name):
        source = safe_video(root, name)
        # Renditions are keyed by source revision, quality and codec. Remove
        # only files belonging to this exact original, never another video.
        cache = root / ".powerbackdrop-cache"
        if cache.is_dir() and not cache.is_symlink():
            for quality in PROFILES:
                for codec in ("avc", "hevc"):
                    file = cache / (rendition_key(source, quality, codec) + ".mp4")
                    if file.is_file() and not file.is_symlink():
                        file.unlink(missing_ok=True)
        source.unlink()
        return
    validate_upload_name(name)
    safe_image(root, name).unlink()
    _encode_cached.cache_clear()
    _thumbnail_cached.cache_clear()


def image_metadata(root: Path) -> list[dict]:
    """Cheap filesystem inventory; thumbnails are generated only on demand."""
    result = []
    for name in scan_library(root):
        try:
            path = (safe_video if is_video(name) else safe_image)(root, name)
            stat = path.stat()
        except (ValueError, OSError):
            continue
        item = {"name": name, "size": stat.st_size, "revision": str(stat.st_mtime_ns), "kind": "video" if is_video(name) else "image"}
        if is_video(name):
            try:
                item.update(probe(path))
            except ValueError:
                item["invalid"] = True
        result.append(item)
    return result


def thumbnail_jpeg(root: Path, name: str, preview: bool = False) -> bytes:
    if is_video(name):
        return poster(safe_video(root, name), (1280, 720) if preview else (480, 270))
    path = safe_image(root, name)
    stat = path.stat()
    return _thumbnail_cached(path, stat.st_mtime_ns, stat.st_size, preview)


@lru_cache(maxsize=48)
def _thumbnail_cached(path: Path, modified_ns: int, size: int, preview: bool) -> bytes:
    with path.open("rb") as handle:
        content = handle.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("Image exceeds size limit")
    try:
        with Image.open(BytesIO(content)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"} or source.width * source.height > 40_000_000:
                raise ValueError("Invalid image")
            # JPEG decoder may downsample before allocating the full image.
            source.draft("RGB", (1280, 720) if preview else (480, 270))
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1280, 720) if preview else (480, 270), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, "JPEG", quality=83)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid image") from exc



def library_usage(root: Path, images: list[dict]) -> dict:
    """Logical bytes of managed originals, renditions and in-flight writes.

    This is a metadata scan, not a media decode; never traverse symlinks.
    An encoder/upload may finish during the scan, so totals are snapshots.
    """
    originals = sum(item["size"] for item in images)
    renditions = temporary = 0

    def size(path):
        try:
            info = path.lstat()
            return info.st_size if stat_module.S_ISREG(info.st_mode) else 0
        except OSError:
            return 0

    for path in root.glob(".upload-*"):
        temporary += size(path)
    cache = root / ".powerbackdrop-cache"
    if cache.is_dir() and not cache.is_symlink():
        for path in cache.iterdir():
            if re.fullmatch(r"[a-f0-9]{64}\.mp4", path.name):
                renditions += size(path)
            elif path.name.startswith(".encode-"):
                temporary += size(path)
    disk = shutil.disk_usage(root)
    return {"original_bytes": originals, "rendition_bytes": renditions,
            "temporary_bytes": temporary, "total_bytes": originals + renditions + temporary,
            "disk_total_bytes": disk.total, "disk_free_bytes": disk.free,
            "file_count": len(images)}

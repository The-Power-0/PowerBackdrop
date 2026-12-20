"""Pure filesystem helpers. Never expose arbitrary paths to network clients."""
from __future__ import annotations

import hashlib
from io import BytesIO
from functools import lru_cache
from pathlib import Path
import re
import secrets

from PIL import Image, ImageOps, UnidentifiedImageError

from .const import MAX_FILE_BYTES, RESOLUTIONS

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
            safe_image(root, path.name)
        except (ValueError, OSError):
            continue
        results.append(path.name)
    return sorted(results, key=str.casefold)


def jpeg_wallpaper(root: Path, name: str, resolution: str) -> tuple[bytes, str]:
    """Validate and cap image dimensions; strip EXIF and encode JPEG."""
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

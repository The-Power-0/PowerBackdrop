"""Bounded, local-only finite video processing. No live inputs or extra container."""
from __future__ import annotations

import asyncio
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import re

_LOGGER = logging.getLogger(__name__)
VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".gif"})
MAX_VIDEO_BYTES = 256 * 1024 * 1024
MAX_RENDITION_BYTES = 80 * 1024 * 1024
MAX_DURATION = 120
CACHE_BYTES = 1024 * 1024 * 1024
# width, height, maximum frames per second, peak video bitrate in kbps
PROFILES = {
    "ultra_low": (854, 480, 15, 500),
    "performance": (1280, 720, 15, 1000),
    "balanced": (1280, 720, 24, 1500),
    "720p_30": (1280, 720, 30, 2000),
    "720p_45": (1280, 720, 45, 3000),
    "720p_60": (1280, 720, 60, 4000),
    "1080p_24": (1920, 1080, 24, 2500),
    "high": (1920, 1080, 30, 3000),
    "1080p_45": (1920, 1080, 45, 4500),
    "ultra": (1920, 1080, 60, 6000),
    "4k_24": (3840, 2160, 24, 10000),
    "maximum": (3840, 2160, 30, 12000),
    "4k_45": (3840, 2160, 45, 16000),
    "4k_60": (3840, 2160, 60, 20000),
}
# Existing profile identifiers remain stable for installed plugins, saved devices
# and cached renditions. The UI is derived from the same authoritative profile table.
QUALITY_LABELS = {"auto": "Automatic", "static": "Static only"}
for _key, (_w, _h, _fps, _rate) in PROFILES.items():
    QUALITY_LABELS[_key] = f"{'4K' if _h == 2160 else str(_h) + 'p'} / {_fps} FPS" + (
        " (experimental)" if _h == 2160 else "")
QUALITY_OPTIONS = tuple(QUALITY_LABELS)
FULL_HD_BY_FPS = {24: "1080p_24", 30: "high", 45: "1080p_45", 60: "ultra"}
CONF_QUALITY = "video_quality"
FORMAT_WHITELIST = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,gif"


def is_video(name):
    return isinstance(name, str) and Path(name).suffix.lower() in VIDEO_EXTENSIONS


def effective_quality(quality, resolution):
    if quality not in QUALITY_OPTIONS:
        raise ValueError("Unknown video quality")
    if quality == "auto":
        return "high" if resolution == "4K" else "performance"
    # Preserve the existing 4K hardware guard, retaining the selected FPS.
    if quality in PROFILES and PROFILES[quality][1] == 2160 and resolution != "4K":
        return FULL_HD_BY_FPS[PROFILES[quality][2]]
    return quality


@lru_cache(maxsize=1)
def hevc_available():
    """Optional encoder; no changes to existing FFmpeg installation required."""
    try:
        return bool(re.search(rb"\blibx265\b", _run("ffmpeg", ["-hide_banner", "-encoders"], 10)))
    except ValueError:
        return False


def playback_profile(quality, capability, fallback):
    """Never exceed the saved quality, even when negotiating a fallback."""
    w, h, fps, rate = PROFILES[quality]
    hevc = capability in ("hevc1080p60", "hevc4k60") and (h <= 1080 or capability == "hevc4k60")
    if fallback:
        # Next lower common combinations: keep motion on high-FPS sources.
        if h == 2160:
            quality = "ultra" if fps >= 60 else "high" if fps >= 30 else "1080p_24"
        elif h == 1080:
            quality = "720p_60" if fps >= 60 else "720p_30" if fps >= 30 else "balanced"
        elif h == 720:
            quality = "balanced" if fps > 24 else "performance" if fps > 15 else "ultra_low"
        if fallback >= 2:
            w, h, fps, rate = PROFILES[quality]
            quality = "high" if h >= 1080 and fps >= 30 else "balanced" if h >= 720 and fps >= 24 else "ultra_low"
    return quality, "hevc" if hevc and fallback < 2 else "avc"


def tool_available():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _run(tool, args, timeout):
    executable = shutil.which(tool)
    if not executable:
        raise ValueError("FFmpeg and ffprobe are required inside Home Assistant")
    command = [executable, *args]
    if tool == "ffmpeg" and shutil.which("nice"):
        command = [shutil.which("nice"), "-n", "10", *command]
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=True)
        return result.stdout
    except (subprocess.SubprocessError, OSError) as exc:
        # FFmpeg's final diagnostics identify encoder/profile/timeout errors.
        # Do not return server paths or raw stderr to device clients.
        details = getattr(exc, "stderr", None)
        if details:
            _LOGGER.debug("%s failed: %s", tool, details[-800:].decode(errors="replace"))
        raise ValueError("Video processing failed or exceeded its time limit") from exc


def _input(path):
    return ["-protocol_whitelist", "file,pipe", "-format_whitelist", FORMAT_WHITELIST, "-i", str(path)]


def probe(path):
    stat = path.stat()
    return _probe(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=128)
def _probe(path, modified, size):
    if size <= 0 or size > MAX_VIDEO_BYTES:
        raise ValueError("Video must be 1 byte to 256 MiB")
    output = _run("ffprobe", ["-v", "error", "-protocol_whitelist", "file,pipe",
        "-format_whitelist", FORMAT_WHITELIST, "-show_entries",
        "format=duration:stream=codec_type,codec_name,profile,level,pix_fmt,width,height,avg_frame_rate,duration:stream_disposition=attached_pic",
        "-of", "json", str(path)], 20)
    try:
        info = json.loads(output)
        stream = next(s for s in info["streams"] if s["codec_type"] == "video"
                      and not s.get("disposition", {}).get("attached_pic"))
        duration = float(info.get("format", {}).get("duration") or stream["duration"])
        w, h = int(stream["width"]), int(stream["height"])
        fps = float(Fraction(stream.get("avg_frame_rate", "0/1")))
    except (ValueError, KeyError, StopIteration, ZeroDivisionError, TypeError, OverflowError) as exc:
        raise ValueError("Unsupported or damaged finite video") from exc
    if not (0 < duration <= MAX_DURATION and 0 < w <= 4096 and 0 < h <= 4096 and w*h <= 16_777_216):
        raise ValueError("Video must be at most 120 seconds and 4096×4096 (16 MP)")
    if not 0 < fps <= 240:
        fps = 15.0
    return {"duration": round(duration, 3), "width": w, "height": h, "fps": fps, "codec": stream.get("codec_name"), "profile": stream.get("profile"),
            "level": stream.get("level"), "pixel_format": stream.get("pix_fmt")}


def safe_video(root, name):
    if (not isinstance(name, str) or not name or name.startswith(".") or Path(name).name != name
            or any(c in name for c in "/\\") or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or len(name.encode("utf-8")) > 240 or not is_video(name)):
        raise ValueError("Invalid video filename")
    path = root / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
        raise ValueError("Video unavailable")
    if not 0 < path.stat().st_size <= MAX_VIDEO_BYTES:
        raise ValueError("Video exceeds size limit")
    return path


def _scale(w, h):
    return f"scale=w='min(iw,{w})':h='min(ih,{h})':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"


def poster(path, size):
    stat = path.stat()
    return _poster(path, stat.st_mtime_ns, stat.st_size, size)


@lru_cache(maxsize=12)
def _poster(path, modified, size_bytes, dimensions):
    probe(path)
    result = _run("ffmpeg", ["-v", "error", "-nostdin", "-threads", "2", *_input(path),
        "-map", "0:V:0", "-frames:v", "1", "-an", "-filter_threads", "1", "-vf", _scale(*dimensions),
        "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"], 25)
    if not result.startswith(b"\xff\xd8") or len(result) > 16 * 1024 * 1024:
        raise ValueError("Could not extract video poster")
    return result


@lru_cache(maxsize=128)
def _digest(path, mtime, size):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def digest(path):
    stat = path.stat()
    return _digest(path, stat.st_mtime_ns, stat.st_size)


def rendition_key(path, quality, codec="avc"):
    # Source stat and profile invalidate an edited original. Hashing the bytes
    # is done only for the encoded output; no repeated full input read on TV polls.
    stat = path.stat()
    # Keep legacy AVC files usable; HEVC has a separate, versioned cache key.
    version = "v1" if codec == "avc" else "v2-hevc"
    return hashlib.sha256(f"{version}|{path.name}|{stat.st_mtime_ns}|{stat.st_size}|{quality}".encode()).hexdigest()


def cache_dir(root):
    parent = root / ".powerbackdrop-cache"
    if parent.is_symlink():
        raise ValueError("Invalid video cache directory")
    parent.mkdir(exist_ok=True, parents=True)
    return parent


def existing(root, key):
    file = cache_dir(root) / (key + ".mp4")
    return file if file.is_file() and not file.is_symlink() and 0 < file.stat().st_size <= MAX_RENDITION_BYTES else None


def prune(root, retain):
    files = sorted((p for p in cache_dir(root).glob("*.mp4") if p.is_file() and not p.is_symlink()),
                   key=lambda p: p.stat().st_mtime_ns)
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= CACHE_BYTES:
            break
        if p != retain:
            size = p.stat().st_size
            p.unlink(missing_ok=True)
            total -= size


def encode(root, name, quality, key, codec="avc"):
    source = safe_video(root, name)
    if rendition_key(source, quality, codec) != key:
        raise ValueError("Video changed while queued")
    info = probe(source)
    w, h, fps, rate = PROFILES[quality]
    fps = min(fps, info["fps"])
    if codec == "hevc":
        # Peak decode budget; CRF normally stays well below this on quiet scenes.
        rate = min(rate, 12000 if h == 2160 else 4000 if h == 1080 else 2400)
    elif codec != "avc":
        raise ValueError("Unknown encoder")
    # Keep every rendition safely inside the TV's cache, even for long clips.
    rate = max(200, min(rate, int(MAX_RENDITION_BYTES * 8 * .88 / 1000 / info["duration"])))
    target = cache_dir(root) / (key + ".mp4")
    fd, scratch = tempfile.mkstemp(prefix=".encode-", suffix=".mp4", dir=target.parent)
    os.close(fd)
    temp = Path(scratch)
    try:
        encoder = (["-c:v", "libx265", "-preset", "veryfast", "-crf", "23",
                    "-tag:v", "hvc1", "-x265-params",
                    "pools=2:frame-threads=1:ref=2:bframes=0:rc-lookahead=8:open-gop=0:log-level=error:"
                    + ("level-idc=5.1" if h == 2160 else "level-idc=4.1")]
                   if codec == "hevc" else
                   ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "23"])
        _run("ffmpeg", ["-y", "-v", "error", "-nostdin", "-threads", "2", *_input(source),
            "-map", "0:V:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-t", str(MAX_DURATION), "-filter_threads", "1", "-vf", f"{_scale(w,h)},fps={fps:.4f}",
            *encoder,
            "-maxrate", f"{rate}k", "-bufsize", f"{rate*2}k",
            "-pix_fmt", "yuv420p", "-profile:v", "main", "-g", str(max(1, round(fps*2))),
            "-movflags", "+faststart", "-f", "mp4", "-fs", str(MAX_RENDITION_BYTES), str(temp)],
            600 if h == 2160 else 240)
        if not 0 < temp.stat().st_size < MAX_RENDITION_BYTES:
            raise ValueError("Optimized video exceeds cache limit")
        out = probe(temp)
        if out["codec"] != ("hevc" if codec == "hevc" else "h264") or out["pixel_format"] != "yuv420p":
            raise ValueError("Unexpected encoded format")
        if abs(out["duration"] - info["duration"]) > max(0.6, 2/fps):
            raise ValueError("Incomplete optimized video")
        if rendition_key(source, quality, codec) != key:
            raise ValueError("Video changed during processing")
        os.replace(temp, target)
        prune(root, target)
        return target
    finally:
        temp.unlink(missing_ok=True)


class VideoQueue:
    """One encode at a time, deduplicated; request handlers never wait for encoding."""
    def __init__(self, runtime):
        self.runtime = runtime
        self.slots = asyncio.Semaphore(1)
        self.jobs = {}
        self.errors = {}

    async def request(self, name, quality, codec="avc"):
        root = self.runtime.root
        path = await self.runtime.hass.async_add_executor_job(safe_video, root, name)
        key = await self.runtime.hass.async_add_executor_job(rendition_key, path, quality, codec)
        ready = await self.runtime.hass.async_add_executor_job(existing, root, key)
        if ready:
            return ready, "ready"
        if key in self.jobs:
            return None, "processing"
        if self.errors.get(key, 0) > time.monotonic():
            return None, "failed"
        self.errors = {k: v for k, v in self.errors.items() if v > time.monotonic()}
        if len(self.jobs) >= 12:
            return None, "processing"
        self.jobs[key] = asyncio.create_task(self._encode(name, quality, key, codec))
        return None, "processing"

    async def _encode(self, name, quality, key, codec):
        try:
            async with self.slots:
                await self.runtime.hass.async_add_executor_job(encode, self.runtime.root, name, quality, key, codec)
        except Exception as exc:
            self.errors[key] = time.monotonic() + (3600 if codec == "hevc" else 120)
            _LOGGER.warning("PowerBackdrop video encoding failed for %s (%s/%s): %s", name, quality, codec, exc)
        finally:
            self.jobs.pop(key, None)

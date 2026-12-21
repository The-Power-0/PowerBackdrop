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
import selectors
import math

_LOGGER = logging.getLogger(__name__)
VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".gif"})
MAX_VIDEO_BYTES = 256 * 1024 * 1024
MAX_RENDITION_BYTES = 80 * 1024 * 1024
MAX_DURATION = 120
CACHE_BYTES = 1024 * 1024 * 1024
MAX_JOBS = 12
MAX_PREPARATIONS = 12
RECENT_JOBS = 24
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


DECODER_CAPABILITIES = ("avc", "hevc1080p60", "hevc4k60")


def avc_safe_quality(quality):
    # Fire TV 4K Plus guarantees AVC only through 4K30.
    return "maximum" if PROFILES[quality][1] == 2160 and PROFILES[quality][2] > 30 else quality


def playback_profile(quality, capability, fallback):
    """Prefer HEVC; never request a codec above its advertised limits."""
    w, h, fps, rate = PROFILES[quality]
    hevc = capability != "avc"  # unknown preparations provision HEVC first
    if fallback:
        if h == 2160:
            quality = "ultra" if fps >= 60 else "high" if fps >= 30 else "1080p_24"
        elif h == 1080:
            quality = "720p_60" if fps >= 60 else "720p_30" if fps >= 30 else "balanced" if fps > 15 else "ultra_low"
        elif h == 720:
            quality = "balanced" if fps > 24 else "performance" if fps > 15 else "ultra_low"
        if fallback >= 2:
            w, h, fps, rate = PROFILES[quality]
            quality = "high" if h >= 1080 and fps >= 30 else "balanced" if h >= 720 and fps >= 24 else "ultra_low"
    if hevc and fallback < 2:
        if capability == "hevc1080p60" and PROFILES[quality][1] == 2160:
            quality = FULL_HD_BY_FPS[PROFILES[quality][2]]
        return quality, "hevc"
    return avc_safe_quality(quality), "avc"


def requested_decoder(headers):
    capability = headers.get("X-PowerBackdrop-Decoder")
    if capability not in DECODER_CAPABILITIES:
        return {"capability": "avc", "source": "legacy", "model": ""}
    model = headers.get("X-PowerBackdrop-Model", "")
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,64}", model):
        model = ""
    source = headers.get("X-PowerBackdrop-Decoder-Source", "android")
    if source not in ("android", "fire_tv_model"):
        source = "android"
    return {"capability": capability, "source": source, "model": model}


def decoder_info(entry):
    info = entry.data.get("decoder_info")
    if isinstance(info, dict) and info.get("capability") in DECODER_CAPABILITIES:
        return info
    return {"capability": None, "source": "unreported", "model": ""}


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
        "format=duration:stream=codec_type,codec_name,profile,level,pix_fmt,width,height,avg_frame_rate,r_frame_rate,duration,bit_rate,sample_aspect_ratio,field_order:stream_disposition=attached_pic:stream_tags=rotate:stream_side_data=rotation",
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
    valid_fps = 0 < fps <= 240
    if not valid_fps:
        fps = 15.0
    try:
        nominal_fps = float(Fraction(stream.get("r_frame_rate", "0/1")))
    except (ValueError, ZeroDivisionError, TypeError, OverflowError):
        nominal_fps = 0
    try:
        bitrate = int(stream.get("bit_rate", 0))
    except (ValueError, TypeError):
        bitrate = 0
    # Some containers (e.g. MKV) omit per-stream bitrate; use a conservative
    # container-wide estimate instead of assuming the stream is inexpensive.
    bitrate = bitrate if bitrate > 0 else math.ceil(size * 8 / duration)
    return {"duration": round(duration, 3), "width": w, "height": h, "fps": fps, "codec": stream.get("codec_name"), "profile": stream.get("profile"),
            "level": stream.get("level"), "pixel_format": stream.get("pix_fmt"), "valid_fps": valid_fps,
            "nominal_fps": nominal_fps, "bitrate": bitrate, "sar": stream.get("sample_aspect_ratio"),
            "field_order": stream.get("field_order"),
            "rotation": any(item.get("rotation", 0) not in (0, "0", None) for item in stream.get("side_data_list", []))
                or stream.get("tags", {}).get("rotate", "0") != "0"}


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


def progress_fields(block, duration):
    """FFmpeg reports microseconds, including the historical out_time_ms field.
    Cap at 99% until output validation and the atomic rename have completed."""
    def number(key, default=0):
        try:
            value = float(block.get(key, default))
            return value if math.isfinite(value) and value >= 0 else default
        except (TypeError, ValueError):
            return default

    elapsed = min(duration, number("out_time_us", number("out_time_ms")) / 1_000_000)
    try:
        speed = float(block.get("speed", "").rstrip("x").strip())
        if not math.isfinite(speed) or speed <= 0:
            speed = 0
    except (ValueError, AttributeError):
        speed = 0
    return {"percent": min(99, round(100 * elapsed / duration, 1)),
            "encoded_seconds": round(elapsed, 2), "duration": duration,
            "frame": int(number("frame")), "fps": round(number("fps"), 1),
            "speed": round(speed, 2), "bytes": int(number("total_size")),
            "eta_seconds": min(86400, math.ceil((duration-elapsed) / speed)) if speed else None}


def run_encoding(args, timeout, duration, report):
    """Drain FFmpeg's machine-readable progress without blocking on a line or
    filling a stderr pipe. Reap the process on every exit, including timeout."""
    executable = shutil.which("ffmpeg")
    if not executable:
        raise ValueError("FFmpeg is required inside Home Assistant")
    command = [executable, "-progress", "pipe:1", "-nostats", "-stats_period", "0.5", *args]
    nice = shutil.which("nice")
    if nice:
        command = [nice, "-n", "10", *command]
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as stderr:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=stderr)
        except OSError as exc:
            raise ValueError("Could not start FFmpeg") from exc
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                pending = b""
                block = {}
                last_update = 0.0
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ValueError("FFmpeg exceeded the encoding time limit")
                    if not selector.select(min(0.5, remaining)):
                        continue
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        selector.unregister(proc.stdout)
                        break
                    pending += chunk
                    lines = pending.split(b"\n")
                    pending = lines.pop()
                    # FFmpeg emits short key=value lines; guard partial lines.
                    if len(pending) > 8192:
                        pending = b""
                    for raw in lines:
                        key, sep, value = raw.decode(errors="replace").partition("=")
                        if not sep:
                            continue
                        block[key.strip()] = value.strip()
                        if key == "progress":
                            now = time.monotonic()
                            if report and (now-last_update >= 0.5 or value.strip() == "end"):
                                report(progress_fields(block, duration))
                                last_update = now
                            block.clear()
            if proc.wait(timeout=max(0.01, deadline-time.monotonic())) != 0:
                stderr.seek(0, os.SEEK_END)
                stderr.seek(max(0, stderr.tell()-800))
                _LOGGER.debug("FFmpeg encode failed: %s", stderr.read().decode(errors="replace"))
                raise ValueError("FFmpeg encoding failed; see Home Assistant logs")
        except subprocess.TimeoutExpired as exc:
            raise ValueError("FFmpeg exceeded the encoding time limit") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()


def bitrate_budget(quality, codec, duration):
    _, h, _, rate = PROFILES[quality]
    if codec == "hevc":
        rate = min(rate, 12000 if h == 2160 else 4000 if h == 1080 else 2400)
    return max(200, min(rate, int(MAX_RENDITION_BYTES * 8 * .88 / 1000 / max(duration, .001))))


def hevc_copy_eligible(info, quality):
    """Copy compatible Main/8-bit HEVC, not just any file bearing that label."""
    w, h, fps, _ = PROFILES[quality]
    return (
        info["codec"] == "hevc" and info["profile"] == "Main"
        and info["pixel_format"] == "yuv420p"
        and 0 < (info.get("level") or 0) <= (153 if h == 2160 else 123)
        and 0 < info["width"] <= w and 0 < info["height"] <= h
        and info["width"] % 2 == 0 and info["height"] % 2 == 0
        and info["valid_fps"] and 0 < info["fps"] <= fps + .01
        and 0 < info["nominal_fps"] <= fps + .01
        and info["sar"] in (None, "N/A", "1:1", "0:1")
        and info["field_order"] in (None, "unknown", "progressive")
        and not info["rotation"]
        and 0 < info["bitrate"] <= bitrate_budget(quality, "hevc", info["duration"]) * 1000
    )


def hevc_usable(root, source, quality, info=None):
    """An existing cache or compatible source also works without libx265."""
    if hevc_available() or existing(root, rendition_key(source, quality, "hevc")):
        return True
    try:
        return hevc_copy_eligible(info if info is not None else probe(source), quality)
    except (ValueError, OSError):
        return False


def preparation_plan(root, name, devices):
    """One preferred, deduplicated rendition per TV; no speculative AVC encode."""
    source = safe_video(root, name)
    info = probe(source)
    specs = {}
    for id_, device in sorted(devices.items()):
        quality = effective_quality(device["quality"], device["resolution"])
        if quality == "static":
            continue
        capability = device.get("decoder")
        quality, codec = playback_profile(quality, capability, 0)
        if codec == "hevc" and not hevc_usable(root, source, quality, info):
            quality, codec = avc_safe_quality(quality), "avc"
        key = rendition_key(source, quality, codec)
        spec = specs.setdefault(key, {"key": key, "wallpaper": name, "quality": quality,
                                     "codec": codec, "duration": info["duration"], "device_ids": []})
        spec["device_ids"].append(id_)
    if len(specs) > MAX_JOBS:
        raise ValueError("Choose fewer TV quality profiles (maximum 12 unique renditions)")
    return {"wallpaper": name, "source": rendition_key(source, "prepare"),
            "qualities": {id_: d["quality"] for id_, d in sorted(devices.items())},
            "resolutions": {id_: d["resolution"] for id_, d in sorted(devices.items())},
            "specs": specs, "cached": {key for key in specs if existing(root, key)}}


def encode(root, name, quality, key, codec="avc", report=None):
    source = safe_video(root, name)
    if rendition_key(source, quality, codec) != key:
        raise ValueError("Video changed while queued")
    info = probe(source)
    w, h, fps, _ = PROFILES[quality]
    fps = min(fps, info["fps"])
    if codec not in ("avc", "hevc"):
        raise ValueError("Unknown encoder")
    rate = bitrate_budget(quality, codec, info["duration"])
    target = cache_dir(root) / (key + ".mp4")
    fd, scratch = tempfile.mkstemp(prefix=".encode-", suffix=".mp4", dir=target.parent)
    os.close(fd)
    temp = Path(scratch)
    try:
        if codec == "hevc" and hevc_copy_eligible(info, quality):
            try:
                if report:
                    report({"method": "copy", "status": "encoding"})
                run_encoding(["-y", "-v", "error", "-nostdin", *_input(source),
                    "-map", "0:V:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                    "-c:v", "copy", "-tag:v", "hvc1", "-movflags", "+faststart",
                    "-f", "mp4", "-fs", str(MAX_RENDITION_BYTES), str(temp)], 120, info["duration"], report)
                if report:
                    report({"status": "validating", "percent": 99, "eta_seconds": None})
                out = probe(temp)
                if (not 0 < temp.stat().st_size < MAX_RENDITION_BYTES
                        or not hevc_copy_eligible(out, quality)
                        or (out["width"], out["height"]) != (info["width"], info["height"])
                        or abs(out["fps"] - info["fps"]) > .01
                        or abs(out["duration"] - info["duration"]) > max(.1, 2/fps)):
                    raise ValueError("Copied video did not meet rendition requirements")
            except (ValueError, OSError):
                # A remux failure may be recoverable through the normal encoder.
                # No invalid or partial output can reach the cache.
                temp.unlink(missing_ok=True)
                if not hevc_available():
                    raise
                _LOGGER.debug("HEVC stream copy not usable for %s; encoding instead", name)
            else:
                if rendition_key(source, quality, codec) != key:
                    raise ValueError("Video changed during processing")
                os.replace(temp, target)
                prune(root, target)
                return target
        if report:
            report({"method": "encode", "status": "encoding"})
        encoder = (["-c:v", "libx265", "-preset", "veryfast", "-crf", "23",
                    "-tag:v", "hvc1", "-x265-params",
                    "pools=2:frame-threads=1:ref=2:bframes=0:rc-lookahead=8:open-gop=0:log-level=error:"
                    + ("level-idc=5.1" if h == 2160 else "level-idc=4.1")]
                   if codec == "hevc" else
                   ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "23"])
        run_encoding(["-y", "-v", "error", "-nostdin", "-threads", "2", *_input(source),
            "-map", "0:V:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-t", str(MAX_DURATION), "-filter_threads", "1", "-vf", f"{_scale(w,h)},fps={fps:.4f}",
            *encoder,
            "-maxrate", f"{rate}k", "-bufsize", f"{rate*2}k",
            "-pix_fmt", "yuv420p", "-profile:v", "main", "-g", str(max(1, round(fps*2))),
            "-movflags", "+faststart", "-f", "mp4", "-fs", str(MAX_RENDITION_BYTES), str(temp)],
            600 if h == 2160 else 240, info["duration"], report)
        if report:
            report({"status": "validating", "percent": 99, "eta_seconds": None})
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
    """One encode at a time, deduplicated, with bounded HA-loop-owned progress."""
    def __init__(self, runtime):
        self.runtime = runtime
        self.slots = asyncio.Semaphore(1)
        self.jobs = {}
        self.errors = {}
        self.records = {}
        self.preparations = {}

    def _record(self, key, name, quality, codec, status, **values):
        self.records[key] = {"key": key, "wallpaper": name, "quality": quality,
                             "codec": codec, "status": status,
                             "percent": 100 if status == "ready" else 0, **values}

    def _trim(self):
        # Keep active jobs and all tracked preparation references. Bound history
        # independently from the on-disk rendition cache.
        keep = set(self.jobs)
        for batch in self.preparations.values():
            keep.update(batch["keys"])
        recent = list(self.records)[-RECENT_JOBS:]
        keep.update(recent)
        self.records = {key: value for key, value in self.records.items() if key in keep}

    def _start(self, key, name, quality, codec, duration=None):
        self.errors.pop(key, None)
        self._record(key, name, quality, codec, "queued", duration=duration)
        self.jobs[key] = asyncio.create_task(self._encode(name, quality, key, codec))
        self._trim()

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
        if len(self.jobs) >= MAX_JOBS:
            return None, "processing"
        self._start(key, name, quality, codec)
        return None, "processing"

    async def prepare(self, name, devices):
        plan = await self.runtime.hass.async_add_executor_job(preparation_plan, self.runtime.root, name, devices)
        specs = plan["specs"]
        self.errors = {k: v for k, v in self.errors.items() if v > time.monotonic()}
        pending = set(specs) - plan["cached"] - set(self.jobs)
        if len(self.jobs) + len(pending) > MAX_JOBS:
            raise ValueError("Encoding queue is full; try again when current jobs finish")
        # Same source, TVs, qualities and rendition keys reuse one batch.
        identifier = hashlib.sha256(json.dumps([plan["source"], plan["qualities"],
            plan["resolutions"], sorted(specs)], sort_keys=True).encode()).hexdigest()[:24]
        if identifier not in self.preparations and len(self.preparations) >= MAX_PREPARATIONS:
            # Do not discard in-progress plans; completed/failed plans may be re-created.
            old = next((key for key, batch in self.preparations.items()
                        if not any(k in self.jobs for k in batch["keys"])), None)
            if old is None:
                raise ValueError("Too many preparations are active; try again later")
            del self.preparations[old]
        batch = {"id": identifier, "wallpaper": name, "source": plan["source"],
                 "qualities": plan["qualities"], "resolutions": plan["resolutions"],
                 "keys": list(specs), "devices": {key: spec["device_ids"] for key, spec in specs.items()}}
        self.preparations.pop(identifier, None)
        self.preparations[identifier] = batch
        # The entire plan fits before queueing any new work.
        for key, spec in specs.items():
            if key in plan["cached"]:
                self._record(key, name, spec["quality"], spec["codec"], "ready",
                             duration=spec["duration"], cached=True)
            elif key not in self.jobs:
                # Explicitly retry failed encodes without waiting for the normal
                # automatic retry cooldown. Never interrupt a running job.
                self._start(key, name, spec["quality"], spec["codec"], spec["duration"])
        self._trim()
        return self.batch_status(batch)

    async def verify_prepared(self, identifier, name, devices):
        if not isinstance(identifier, str):
            raise ValueError("Transcode the selected video before applying it")
        batch = self.preparations.get(identifier)
        if not batch:
            raise ValueError("Preparation expired; transcode the selection again")
        plan = await self.runtime.hass.async_add_executor_job(preparation_plan, self.runtime.root, name, devices)
        if (batch["wallpaper"] != name or batch["source"] != plan["source"]
                or batch["qualities"] != plan["qualities"] or batch["resolutions"] != plan["resolutions"]
                or not set(plan["specs"]).issubset(batch["keys"])):
            raise ValueError("Selection, source or decoder capability changed; transcode again")
        missing = set(plan["specs"]) - plan["cached"]
        if missing:
            for key in missing - set(self.jobs):
                if self.records.get(key, {}).get("status") == "ready":
                    self.records[key].update(status="expired", percent=0, error="Cached rendition was removed")
            raise ValueError("Renditions are not ready; transcode or wait for encoding to finish")

    def batch_status(self, batch):
        rows = []
        for key in batch["keys"]:
            row = self.records.get(key, {"key": key, "status": "expired", "percent": 0})
            rows.append({**row, "device_ids": batch["devices"][key]})
        statuses = {row["status"] for row in rows}
        active = bool(statuses & {"queued", "encoding", "validating"})
        status = "processing" if active else "ready" if not statuses or statuses == {"ready"} else "failed"
        return {"id": batch["id"], "wallpaper": batch["wallpaper"], "qualities": batch["qualities"],
                "status": status, "percent": round(sum(r["percent"] for r in rows) / len(rows), 1) if rows else 100,
                "jobs": rows}

    def snapshot(self):
        records = list(self.records.values())
        jobs = [dict(r) for r in records if r["key"] in self.jobs]
        jobs += [dict(r) for r in reversed(records) if r["key"] not in self.jobs][:RECENT_JOBS]
        return {"video_queue": len(self.jobs), "transcodes": jobs,
                "preparations": [self.batch_status(b) for b in reversed(list(self.preparations.values()))]}

    def _progress(self, key, values):
        record = self.records.get(key)
        if record is not None and key in self.jobs:
            if "method" in values and record.get("method") != values["method"]:
                # A failed lossless remux can fall back to a fresh encode.
                record.update(percent=0, encoded_seconds=0, fps=0, speed=0, eta_seconds=None)
            if "percent" in values:
                values = {**values, "percent": max(record["percent"], values["percent"])}
            record.update(values)

    async def _encode(self, name, quality, key, codec):
        try:
            async with self.slots:
                self._progress(key, {"status": "encoding"})
                loop = asyncio.get_running_loop()
                def report(values):
                    try:
                        loop.call_soon_threadsafe(self._progress, key, values)
                    except RuntimeError:
                        pass  # HA is shutting down
                await self.runtime.hass.async_add_executor_job(encode, self.runtime.root, name, quality, key, codec, report)
                self._progress(key, {"status": "ready", "percent": 100, "eta_seconds": None})
        except Exception as exc:
            self.errors[key] = time.monotonic() + (3600 if codec == "hevc" else 120)
            if len(self.errors) > 128:
                self.errors.pop(min(self.errors, key=self.errors.get), None)
            self._progress(key, {"status": "failed", "error": str(exc)[:160] if isinstance(exc, ValueError) else "Encoding failed; see Home Assistant logs", "eta_seconds": None})
            _LOGGER.warning("PowerBackdrop video encoding failed for %s (%s/%s): %s", name, quality, codec, exc)
        finally:
            self.jobs.pop(key, None)
            self._trim()

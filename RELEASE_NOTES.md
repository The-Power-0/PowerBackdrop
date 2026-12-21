# PowerBackdrop 0.6.1 Beta

- Explicit prepare-then-apply dashboard workflow: select a video, TVs and staged quality per TV; Transcode generates matching negotiated renditions without updating assignments or sending ADB refreshes.
- Live FFmpeg percentage, encoded duration, encoding FPS, speed and ETA, real queued/encoding/validation/ready/failed states, and aggregate readiness. Resume the latest preparation from the queue.
- Deduplicated profile and codec preparation, cache reuse, bounded background work and lightweight progress polling. Apply verifies source and current cache before changing wallpaper and quality together.
- Existing image, scheduling, legacy API and automatic video delivery paths remain. No PowerLauncher or plugin APK changes.
- Encoding history and preparations are in memory; restart HA and transcode again to reuse completed caches. Physical-device playback behavior still depends on the existing launcher/decoder.

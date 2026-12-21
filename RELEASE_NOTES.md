## PowerBackdrop 0.5.1 Beta — Expanded video quality

- Choose any of 12 resolution/frame-rate combinations in each TV's Home Assistant video quality selector: 720p, 1080p and 4K at 24, 30, 45 or 60 FPS.
- Retains Automatic, Static only, 480p/15 FPS and 720p/15 FPS, existing saved profiles, cached renditions, library assignments, schedules and dashboard placement.
- Profile options are defined on the server and exposed by the manager API; manual settings are scoped to the selected TV.
- Resolution and FPS are maximums, never upscaled or interpolated. A 1080p-registered TV caps a 4K request at 1080p while preserving the selected FPS; the manager shows the effective limit.
- 4K modes are experimental and have a bounded ten-minute encoding timeout. The existing single-job queue, 80 MiB rendition limit and 1 GiB cache remain in place.
- Compatible with the existing PowerBackdrop Plugin 0.5.0 beta and PowerLauncher video wallpaper support. The plugin's on-device quality menu retains its existing presets.

Update to v0.5.1b1 in HACS, restart Home Assistant, and refresh the browser/app. Select quality in PowerBackdrop under each TV. Actual 4K/45 and 4K/60 decoding and encoding performance still needs device/server testing.

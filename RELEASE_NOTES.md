# PowerBackdrop 0.6.0 Beta

- Negotiate optional HEVC Main hardware-friendly 1080p60 / 4K60 renditions with PowerBackdrop Plugin 0.6.0 and PowerLauncher 0.9.7.
- Preserve AVC and existing profile IDs, tokens, assignments, schedules and dashboard placement. Separate codec cache keys; no extra Docker service or GPU access.
- Bounded, assignment-scoped lower-quality fallback and authenticated playback snapshots in the TV cards.
- Real FFmpeg 1080p60 and 4K60 encode tests, codec/profile/cache and request authorization regressions. Physical Fire TV playback must still be tested; target quality is not guaranteed.

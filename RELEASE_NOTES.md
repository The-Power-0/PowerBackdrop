## PowerBackdrop 0.5.0 Beta

- Central mixed image/video/GIF library, shared assignments, rotations, thumbnails and existing dashboard placement.
- Low-priority server-side FFmpeg optimization inside Home Assistant; cached, muted H.264 MP4 renditions and JPEG posters.
- Device-specific automatic and manual quality profiles with bounded encoding, storage and authenticated v2 delivery.
- Existing v1 clients receive JPEG posters; no changes to existing device tokens, image assignments or dashboards.
- No new Docker container, GPU requirement, streaming service or continuous encode.

Install v0.5.0b1 through HACS, restart HA and refresh the dashboard. Check FFmpeg/ffprobe and libx264 inside HA. For video playback upgrade the plugin to 0.5.0 beta and PowerLauncher to 0.9.3 beta. Physical TV and live HA validation are still required.

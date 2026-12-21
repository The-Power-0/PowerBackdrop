# PowerBackdrop 0.6.2 Beta

- Skip recompression for compatible HEVC Main 8-bit wallpapers that already fit the selected resolution, FPS, decoder level, average bitrate and storage limits (including 4K60).
- Lossless FFmpeg stream copy to a muted fast-start hvc1 MP4, with output validation and fallback to the existing encoder when needed. No change to original files or existing cache keys.
- Dashboard reports Remuxing and Stream copied · no re-encode; the staged Transcode → Apply workflow remains unchanged.
- A compatible HEVC source or existing cached rendition can be used without libx265. Unknown or AVC-only clients may still need an AVC rendition.
- Real 4K60 HEVC packet-hash equality regression test, compatibility and existing transcoding checks. Physical device playback is not yet verified.

## PowerBackdrop 0.1.1 Beta

- Adds `powerbackdrop.refresh_provider` with explicit PowerLauncher/Arc selection and automatic package detection.
- Supports `refresh: true` in `powerbackdrop.apply_wallpaper` to save a wallpaper and request a refresh through the configured Android Debug Bridge media player.
- Multi-TV requests run concurrently; saved wallpaper selection remains even when a refresh fails.
- Requires PowerLauncher 0.8.0 Beta and PowerBackdrop Plugin 0.1.1 Beta for on-demand refresh. Stock Arc 1.3.0 still polls periodically.

Existing HA configuration and device tokens remain intact. Prerelease channel; physical TV testing of the new refresh command is pending.

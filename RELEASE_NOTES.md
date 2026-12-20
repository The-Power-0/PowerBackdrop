## PowerBackdrop 0.2.0 Beta

A complete centralized wallpaper-management sidebar panel for Home Assistant.

- Multi-image upload with validation, searchable lazy-loaded gallery, preview, deletion and shared library rescan.
- Apply a wallpaper to one, several or all configured TVs; default immediate refresh via PowerLauncher, with per-TV request results.
- See saved assignments, last plugin retrieval and ADB status without exposing device tokens. A successful refresh command is not a screen-rendering confirmation.
- Persistent daily and interval schedules, ordered playlists, recurring seasonal date ranges, conflict checks and offline catch-up.
- Existing Wallpaper select entities now request an immediate refresh when ADB is configured; existing service-call defaults remain unchanged.
- Admin-only management API, protected thumbnails, no overwrite on upload, and deletion safeguards for assigned/scheduled images.

**Upgrade:** enable beta versions in HACS, select 0.2.0b1, restart HA, refresh the browser/app and open PowerBackdrop in the sidebar as an administrator. Existing device tokens, profiles and wallpaper files remain unchanged. No additional TV APK is required if PowerBackdrop Plugin 0.1.1 Beta and PowerLauncher 0.8.0 Beta are installed. 

**Beta limitations:** JPEG, PNG and WebP static images only; no live feeds/video. Management UI and schedule timing need live Home Assistant/Fire TV validation. The test suite includes backend helper/management API checks and an isolated browser fixture, rather than a complete running HA installation. Clear assignment does not erase the launcher cache.

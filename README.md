<p align="center"><img src="assets/PowerBackdrop_Master.svg" width="360" alt="PowerBackdrop"></p>
<p align="center"><strong>PowerBackdrop</strong><br>One wallpaper library. Every TV.</p>

[![Validate](https://github.com/The-Power-0/PowerBackdrop/actions/workflows/validate.yml/badge.svg)](https://github.com/The-Power-0/PowerBackdrop/actions/workflows/validate.yml)

**0.6.4 Beta** · Independent Home Assistant custom integration for centralized wallpapers with [PowerBackdrop-Plugin](https://github.com/The-Power-0/PowerBackdrop-Plugin), a native PowerLauncher and Arc Launcher wallpaper provider.

## Features

- **PowerBackdrop sidebar panel**: upload, preview, search, delete, assign and schedule images and videos directly in Home Assistant.
- One shared local media folder; independent wallpaper selection per TV.
- Daily and interval rotations, ordered image playlists and optional recurring seasonal date ranges.
- Last plugin retrieval and refresh-request status for each TV; no claims of actual screen rendering.
- Set the same image on all devices in a single Home Assistant action.
- Efficient JPEG output capped to 1080p or 4K; supports JPEG, PNG and WebP originals.
- Device-specific authentication; no HA long-lived access token on the TV.
- Plugin caches the last successful image and operates only when the launcher requests it.
- Protected PowerLauncher ADB refresh; the stock Arc refresh command remains experimental.

## Install in HACS / Marketplace

Add this repository as an **Integration** custom repository:
`https://github.com/The-Power-0/PowerBackdrop`

Install PowerBackdrop, restart Home Assistant, then go to **Settings → Devices & services → Add integration → PowerBackdrop**. Repeat for each TV. Save the generated device ID and token during setup; each device has its own token. Choose the maximum display resolution. The optional ADB media_player entity is needed for on-demand launcher refresh.

If using a version of HA or HACS with prerelease filtering, enable beta/prerelease releases. Manual installation: copy `custom_components/powerbackdrop` to your HA configuration's `custom_components/` folder and restart.

## Use PowerBackdrop inside an existing dashboard

PowerBackdrop can also run as a full-width tab on any existing editable Home Assistant dashboard. After upgrading to v0.6.4b1, restart HA and refresh your browser/app.

1. Open the PowerBackdrop sidebar panel.
2. Click **Add to dashboard** and choose an existing storage dashboard.
3. Press **Add tab**, then follow the link to the new view. Existing views and dashboard settings remain unchanged.
4. Optionally check **Hide standalone PowerBackdrop sidebar entry after adding tab** before adding the view. This is a global preference saved across restarts. Both placements manage the same library, TVs and schedules.
5. The embedded card includes **Show sidebar entry** / **Hide sidebar entry** to restore or hide the standalone entry at any time. If the dashboard is removed, open `/powerbackdrop` directly as an administrator and restore it there.

The card is loaded automatically by the integration. No HACS Lovelace resource or extra JavaScript file is required. For a manually managed YAML dashboard (or a placement of your choice), append the following view to its existing `views:` list:

```yaml
- title: PowerBackdrop
  path: powerbackdrop
  icon: mdi:wallpaper
  type: panel
  cards:
    - type: custom:powerbackdrop-card
```

The placement wizard does not convert generated dashboards, edit YAML dashboards, replace a conflicting view, or duplicate an already-installed PowerBackdrop tab. Dashboard modifications use the current user's HA administrator authorization. Avoid simultaneous edits in another dashboard editor while adding the view. Management remains administrator-only even when a card is visible on a shared dashboard.

## Manage wallpapers

After installing or updating to **0.6.4 Beta**, restart Home Assistant and refresh the browser/app. Open **PowerBackdrop** in the sidebar (administrators only).

1. **Upload media**: select JPEG, PNG, WebP, MP4, M4V, MOV, MKV, WebM, AVI or GIF files, or drag and drop them. Each original is stored once on the HA server, and thumbnails are generated on demand. Each TV receives only its selected rendition.
2. Select an image in the gallery, choose one or more TVs, then press **Apply**. Immediate refresh defaults to PowerLauncher and requires the configured Android Debug Bridge media player. Auto detection and an experimental Arc command are available.
3. Review the TV cards for saved assignments, the last successful plugin retrieval and the most recent ADB refresh result. These are delivery indicators, not confirmation of what is visible on screen.
4. **Clear assignment** removes the saved preference; the TV may retain its last cached wallpaper. Select an unused wallpaper and choose **Delete selected** in the library. Assigned wallpapers, schedule members and actively encoding videos are protected against deletion. Deleting a video removes its current-revision optimized renditions as well.
5. Create daily or interval schedules under **Schedules & rotations**. Add one or more images in order, select TVs, and optionally enter annual season start/end dates (MM-DD, including ranges that cross New Year). Schedules run in Home Assistant's local timezone; only one enabled schedule can target a TV during overlapping seasons. Daily schedules catch up once on the same day; interval rotations resume without replaying missed changes. Edits reset the playlist and run history. Scheduled assignments persist and are retrieved the next time a TV connects.

The integration keeps the same shared folder as previous versions: `/media/powerbackdrop` (if HA has a local media directory) or `/config/powerbackdrop/wallpapers`. Still images are limited to 32 MiB and 40 million source pixels. Video inputs are limited to 256 MiB, 120 seconds, 4096 pixels per dimension and 16 million source pixels. Animated GIF is processed as video; animated WebP is not supported. Uploads validate actual media and never overwrite existing originals. Files added externally can be picked up with **Rescan**. No configuration.yaml panel entry or dashboard resource is needed.

### Storage management

The library displays the combined logical sizes of original wallpapers, optimized video renditions and temporary upload/encoding files, plus available space on the library filesystem. Deleting an unused file frees its original and any matching current-revision rendition files; older orphaned revisions remain subject to the existing bounded server cache policy.

With PowerBackdrop Plugin 0.6.2 Beta or newer, each TV card shows its PowerBackdrop media cache size and file count, internal filesystem used/available space, and the timestamp of the last storage report. Refresh a TV to collect a fresh report; offline or older devices may show no report. Reports are in-memory snapshots, not live ADB queries. The plugin keeps only the current validated optimized image, or video plus poster, and removes obsolete managed files after a successful switch. Failed downloads and pending encodes retain the last usable wallpaper. Clearing an HA assignment alone does not remove a TV's last cached wallpaper.

Each TV retains its Wallpaper select entity and its existing device ID, token, resolution and wallpaper selection. Install [PowerBackdrop-Plugin 0.5.0 Beta](https://github.com/The-Power-0/PowerBackdrop-Plugin/releases/tag/v0.5.0-beta) and select PowerBackdrop in [PowerLauncher](https://github.com/The-Power-0/PowerLauncher/releases) (or Arc Launcher). Switching the select entity requests refresh automatically when ADB is configured. Existing automation service default behavior is unchanged unless `refresh: true` is specified.

## Automations

Apply to all configured TVs:

```yaml
action: powerbackdrop.apply_wallpaper
data:
  wallpaper: Christmas.jpg
```

Apply only to particular device IDs:

```yaml
action: powerbackdrop.apply_wallpaper
data:
  wallpaper: Winter.png
  device_ids:
    - living_room
    - bedroom
```

Refresh the available library:

```yaml
action: powerbackdrop.refresh_library
data: {}
```

**PowerLauncher support** (requires [PowerLauncher 0.8.0 Beta](https://github.com/The-Power-0/PowerLauncher/releases/tag/v0.8.0-beta), [PowerBackdrop Plugin 0.5.0 Beta](https://github.com/The-Power-0/PowerBackdrop-Plugin/releases/tag/v0.5.0-beta), and a configured Android Debug Bridge media player). Trigger a refresh:

```yaml
action: powerbackdrop.refresh_provider
data:
  device_ids:
    - living_room
```

The refresh action does not confirm the wallpaper is visible. Auto targets PowerLauncher if installed and otherwise sends the proposed Arc command. To apply and request a refresh in one action, set `refresh: true` in `powerbackdrop.apply_wallpaper`; optionally set `launcher: powerlauncher` or `launcher: arc` explicitly. A refresh failure does not roll back a successfully saved wallpaper selection. Stock Arc 1.3.0 polls approximately every 30 minutes; the proposed on-demand command is tracked in [Arc Launcher issue #139](https://github.com/meddouribadis/arclauncher/issues/139). Changing a selection in HA does not itself launch Arc or interrupt playback.

## Video wallpapers — 0.6.4 Beta

Install [PowerLauncher 0.9.7 Beta](https://github.com/The-Power-0/PowerLauncher/releases/tag/v0.9.7-beta) and [PowerBackdrop Plugin 0.6.1 Beta](https://github.com/The-Power-0/PowerBackdrop-Plugin/releases/tag/v0.6.1-beta) for the optimized engine. Earlier video-capable launchers retain AVC delivery; older launchers receive a static poster. JPEG wallpapers work without FFmpeg.

**Server prerequisites:** FFmpeg and ffprobe with the libx264 encoder available on the PATH of the existing Home Assistant process. For Home Assistant Container, check:

```sh
sudo docker exec homeassistant ffmpeg -version
sudo docker exec homeassistant ffprobe -version
sudo docker exec homeassistant ffmpeg -encoders | grep libx264
```

No extra Docker service, GPU access or custom server is required. If the executables are missing, videos are disabled until a supported FFmpeg installation is available inside the HA environment. The dashboard reports availability.

Upload a video or GIF, select it in the library, choose TVs and stage a video quality per TV in the manager. Press **Transcode** to prepare the selected wallpaper for those exact TV quality choices. This does not modify either the saved quality or assignment and does not send a TV refresh. Watch real FFmpeg progress in the dashboard: percent, encoded time, encoding FPS, speed, and estimated remaining time; jobs then validate their outputs. **Apply** becomes available when the prepared renditions are ready. It saves the staged qualities and wallpaper together and optionally requests refresh. Still images and Static only selections do not require a transcode. The existing plugin quality settings and automatic/scheduled assignments continue to work independently. The server processes one job at a time at reduced priority with two encoding threads. It produces muted H.264 or negotiated HEVC Main MP4, yuv420p, at capped resolution/bitrate/frame rate, plus a poster. HEVC requires libx265 in the existing FFmpeg build; AVC remains available if missing or an HEVC encode fails. Manual transcode uses the last capability advertised by each authenticated TV; this capability is persisted in the TV config entry. Unknown clients prepare only HEVC when available, not speculative AVC; a legacy or AVC-only client may need a new rendition at retrieval. Known Fire TV Stick 4K Plus (AFTMA08C15) and Lite (AFTSS) advertise their documented HEVC limits via plugin 0.6.1. AVC is limited to 4K30 or 1080p60, and HEVC-only 1080p clients stay at 1080p rather than switching to 4K AVC. The dashboard explains the capability source, model, delivered codec and fallback reason. After upgrading, refresh the wallpaper provider once on every TV so their new capabilities are recorded. Identical source, profile and codec combinations are deduplicated, including across TVs, and cached outputs are reused. Existing automation and plugin-triggered assignments can still encode on first retrieval. No continuous transcoding or streaming. Automatic selects 720p/15fps for 1080p TVs and 1080p/30fps for 4K TVs. The Home Assistant manager now offers all combinations of 720p, 1080p and 4K with 24, 30, 45 and 60 FPS, plus Automatic, Static only, 480p/15 FPS and 720p/15 FPS. Existing saved quality profiles are retained. The updated Android plugin offers all the same profile combinations.

| Resolution | Frame-rate options |
| --- | --- |
| 720p | 24, 30, 45, 60 FPS |
| 1080p | 24, 30, 45, 60 FPS |
| 4K (experimental) | 24, 30, 45, 60 FPS |

Compatible HEVC Main 8-bit sources that already fit the selected resolution, frame-rate, decoder level and average bitrate/cache budget are **stream copied**, not re-encoded. PowerBackdrop remuxes only the existing video stream to a silent, fast-start MP4, preserving compressed frames unchanged. The dashboard displays Remuxing and Stream copied · no re-encode. Incompatible files, including smaller target profiles requiring downscaling or frame-rate reduction, are transcoded as before. Copy also works without libx265; legacy or AVC-only devices can still require an AVC rendition. Existing cached files are reused.

Each selection is a maximum, not a forced output: no upscaling or frame interpolation, and aspect ratio is preserved. If a TV is registered as 1080p, a selected 4K profile is capped at 1080p at the same frame rate, as shown by the effective limit in the manager. Prefer the lower profiles on Fire TV Stick Lite. 4K/45 and 4K/60 may exceed device decoder capabilities or the server's encode budget; test on the 4K device first. 4K encoding has a bounded ten-minute timeout; lower profiles retain the four-minute limit.

The dashboard polls lightweight queue status about every 1.5 seconds while jobs are active; it does not re-scan the library on each progress poll. Queue jobs continue if you leave the dashboard; use **Resume preparation** to recover the latest plan. The progress is in-memory; after restarting HA, transcode again to reuse completed cached outputs. If a source, target quality or device capability changes, or cached files are evicted, prepare again. Failed encodes are reported and can be retried, without changing the TVs. The manual workflow prepares the selected video, not every file in the library.

Each output is limited to 80 MiB, with a 1 GiB server rendition cache. The TV downloads and verifies only its current selected rendition, then loops it locally while Home is visible; old media remains until the replacement is ready. Posters provide fallback while preparing or on playback failure. The UI distinguishes processing/delivery status from separate timestamped renderer metrics reported by PowerLauncher 0.9.7. A missing ADB refresh falls back to normal provider polling. Device-specific authorization applies to media, poster and quality endpoints.

### Performance testing (experimental)

- Fire TV Stick Lite: select **1080p / 60 FPS**. Fire TV Stick 4K Plus: select **4K / 60 FPS**. These are targets, not physical-device validation.
- For compatible hardware, HEVC uses capped rates of 4 Mbps at 1080p and 12 Mbps at 4K, a Main 8-bit profile, closed GOPs, no B-frames and two reference frames. Older clients continue using the original AVC cache. No source frame interpolation.
- Wait for processing/delivery; 4K can take up to ten minutes per encode, and the single queue is shared. The launcher checks while processing for up to roughly 23 minutes, then returns to normal polling.
- After 30 and 60 seconds of real playback, the TV card shows source format, renderer output FPS, dropped frames, decoder, startup, launcher process CPU/PSS and input dispatch latency when keys were used. Metrics are snapshots, not continuous telemetry or proof that every frame reached the display.
- If repeated failures or two poor throughput windows occur, the launcher asks for a lower video rendition without changing the saved preferred quality. Explicit refresh reattempts the saved quality. Static remains the final fallback.
- Test remote navigation, wallpaper-only mode, repeated short loops and app switching on physical hardware before changing automatic defaults. ADB diagnostic: `adb logcat -d -s PowerLauncher PowerBackdrop`.

## Protocol v1

`GET /api/powerbackdrop/v1/<device_id>/wallpaper` with `X-PowerBackdrop-Token: <device access token>`.
Returns a JPEG and an ETag, 304 when unchanged, 401 for invalid credentials, or 404 when no valid image is selected. Use HTTPS when possible; plain HTTP is for trusted LANs only. No directory listing or arbitrary path access is exposed by the endpoint. The separate management API requires an authenticated HA administrator for every operation, including thumbnails. Device tokens are never returned by the management API.

## Beta limitations

Finite local video files and still images are supported. Live streams, remote feeds, and online wallpaper services are intentionally out of scope. The PowerLauncher wallpaper plugin discovery fix was confirmed on a Fire TV Stick Lite. The management panel is a beta: CI validates backend logic and a browser fixture, but deployment on a live Home Assistant instance and end-to-end refresh timing still need physical-device validation. Delivery timestamps are in-memory since the last Home Assistant restart. Schedules and assignments persist on disk. No automatic firmware/launcher updates or device power changes. To change a lost token, remove and re-add the HA TV entry and update the APK.

## HACS default repository readiness

This repository includes `hacs.json`, a config-flow manifest, English translations, service documentation, licensing and HACS/Hassfest CI. Official HACS inclusion is not claimed; validation must pass and a full release must exist before submitting a PR to [hacs/default](https://github.com/hacs/default). Local brand assets are included for Home Assistant 2026.3 and newer.

## License

Apache-2.0. Independent project; not affiliated with Arc Launcher, Amazon, Projectivy Launcher or Home Assistant.


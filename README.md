<p align="center"><img src="assets/PowerBackdrop_Master.svg" width="360" alt="PowerBackdrop"></p>
<p align="center"><strong>PowerBackdrop</strong><br>One wallpaper library. Every TV.</p>

[![Validate](https://github.com/The-Power-0/PowerBackdrop/actions/workflows/validate.yml/badge.svg)](https://github.com/The-Power-0/PowerBackdrop/actions/workflows/validate.yml)

**0.1.1 Beta** · Independent Home Assistant custom integration for centralized wallpapers with [PowerBackdrop-Plugin](https://github.com/The-Power-0/PowerBackdrop-Plugin), a native PowerLauncher and Arc Launcher wallpaper provider.

## Features

- One shared local media folder; independent wallpaper selection per TV.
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

## Upload wallpapers

The integration creates a `powerbackdrop` folder inside HA's configured local media directory (commonly `/media/powerbackdrop`). If no local media directory is configured, it creates `/config/powerbackdrop/wallpapers`.

Upload JPEG, PNG or WebP files to that folder using HA Media → My media (where upload is supported) or your normal server file manager. The beta expects files directly inside that folder (no nested albums). Files are limited to 32 MiB and 40 million source pixels. Run the **Refresh wallpaper library** button or action after adding or removing files.

Each device has a **Wallpaper** select entity. Choose the image to apply. Install the signed plugin APK from [plugin releases](https://github.com/The-Power-0/PowerBackdrop-Plugin/releases), enter HA URL (e.g. `http://YOUR_HA_IP:8123`), device ID and token, then select the provider in PowerLauncher or Arc Launcher.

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

**PowerLauncher support** (requires [PowerLauncher 0.8.0 Beta](https://github.com/The-Power-0/PowerLauncher/releases/tag/v0.8.0-beta), [PowerBackdrop Plugin 0.1.1 Beta](https://github.com/The-Power-0/PowerBackdrop-Plugin/releases/tag/v0.1.1-beta), and a configured Android Debug Bridge media player). Trigger a refresh:

```yaml
action: powerbackdrop.refresh_provider
data:
  device_ids:
    - living_room
```

The refresh action does not confirm the wallpaper is visible. Auto targets PowerLauncher if installed and otherwise sends the proposed Arc command. To apply and request a refresh in one action, set `refresh: true` in `powerbackdrop.apply_wallpaper`; optionally set `launcher: powerlauncher` or `launcher: arc` explicitly. A refresh failure does not roll back a successfully saved wallpaper selection. Stock Arc 1.3.0 polls approximately every 30 minutes; the proposed on-demand command is tracked in [Arc Launcher issue #139](https://github.com/meddouribadis/arclauncher/issues/139). Changing a selection in HA does not itself launch Arc or interrupt playback.

## Protocol v1

`GET /api/powerbackdrop/v1/<device_id>/wallpaper` with `X-PowerBackdrop-Token: <device access token>`.
Returns a JPEG and an ETag, 304 when unchanged, 401 for invalid credentials, or 404 when no valid image is selected. Use HTTPS when possible; plain HTTP is for trusted LANs only. No directory listing or arbitrary path access is exposed by the endpoint.

## Beta limitations

Static images only, not video. Upload uses existing HA media/file management rather than a custom gallery card. The first beta connected to three physical Fire TVs; the new launcher-discovery and on-demand refresh paths need physical-device validation. No automatic firmware/launcher updates or device power changes. To change a lost token, remove and re-add the HA TV entry and update the APK.

## HACS default repository readiness

This repository includes `hacs.json`, a config-flow manifest, English translations, service documentation, licensing and HACS/Hassfest CI. Official HACS inclusion is not claimed; validation must pass and a full release must exist before submitting a PR to [hacs/default](https://github.com/hacs/default). Local brand assets are included for Home Assistant 2026.3 and newer.

## License

Apache-2.0. Independent project; not affiliated with Arc Launcher, Amazon, Projectivy Launcher or Home Assistant.

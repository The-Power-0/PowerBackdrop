## PowerBackdrop 0.2.1 Beta

- Add PowerBackdrop as a full-width tab inside an existing Home Assistant dashboard: use **Add to dashboard** from the existing sidebar panel, then choose a storage dashboard.
- The new `custom:powerbackdrop-card` is automatically registered by the integration, uses the same library/TVs/schedules, and can also be placed manually.
- Dashboard configuration is fetched immediately before adding the tab. Existing views are preserved; duplicates, conflicting paths and generated dashboards are handled safely.
- Retains the standalone sidebar panel; hide it via Home Assistant sidebar customization if desired.
- Clarifies TV media-player state versus ADB configuration in the device cards.

**Upgrade:** install v0.2.1b1 from HACS, restart Home Assistant, refresh your browser/app. Existing configuration, tokens and wallpapers remain intact. No TV APK or dashboard resource update is needed. The panel and embedded card are administrator-only. Browser tests exercise simulated HA dashboard APIs; live dashboard validation remains pending.

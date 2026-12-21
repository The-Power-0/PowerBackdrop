## PowerBackdrop 0.2.2 Beta

- The dashboard placement dialog can hide the standalone PowerBackdrop sidebar entry after creating or confirming the dashboard tab.
- Embedded cards have a Show/Hide sidebar entry button. The preference is global, administrator-only and persists across HA restarts.
- The standalone /powerbackdrop URL remains accessible to administrators for recovery even when hidden; no dashboard or stored data is deleted.
- Existing dashboards, wallpaper assignments, schedules and TV APKs remain unchanged.

Upgrade via HACS to v0.2.2b1, restart HA, then refresh your browser. Browser and backend tests exercise the visibility workflow with simulated HA boundaries; live HA verification is pending.

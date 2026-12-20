"""Persist schedules in HA storage; run them without involving the TVs."""
from datetime import timedelta
import logging

from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .schedule_rules import clean_schedule, is_due, MAX_SCHEDULES

_LOGGER = logging.getLogger(__name__)


class ScheduleManager:
    def __init__(self, runtime):
        self.runtime = runtime
        self.store = Store(runtime.hass, 1, "powerbackdrop.schedules")
        self.rules = []

    async def async_start(self):
        data = await self.store.async_load()
        self.rules = data.get("rules", []) if data else []
        async_track_time_interval(self.runtime.hass, self.tick, timedelta(minutes=1),
                                  cancel_on_shutdown=True)

    async def put(self, data):
        rule_id = data.get("id")
        original = next((r for r in self.rules if r["id"] == rule_id), None)
        if rule_id and not original:
            raise ValueError("Schedule does not exist")
        if not original and len(self.rules) >= MAX_SCHEDULES:
            raise ValueError("Maximum number of schedules reached")
        rule = clean_schedule(data, self.runtime.entries, self.runtime.names, self.rules, original)
        updated = [r for r in self.rules if r["id"] != rule_id] + [rule]
        await self.store.async_save({"rules": updated})
        self.rules = updated
        return rule

    async def remove(self, rule_id):
        updated = [r for r in self.rules if r["id"] != rule_id]
        if len(updated) == len(self.rules):
            raise ValueError("Schedule does not exist")
        await self.store.async_save({"rules": updated})
        self.rules = updated

    async def tick(self, _now):
        now = dt_util.now()
        async with self.runtime.lock:
            changed = False
            for rule in self.rules:
                if not is_due(rule, now):
                    continue
                changed = True
                # Record attempted run to avoid retrying each minute on errors.
                rule["last_run"] = now.isoformat()
                try:
                    entries = self.runtime.get_targets(rule["device_ids"])
                    name = rule["images"][rule["cursor"] % len(rule["images"])]
                    result = await self.runtime.apply_locked(entries, name, rule["refresh"], rule.get("launcher", "powerlauncher"))
                    rule["cursor"] = (rule["cursor"] + 1) % len(rule["images"])
                    failed = [r["title"] for r in result if r["refresh"] in ("failed", "unavailable")]
                    rule["last_error"] = "Refresh not sent: " + ", ".join(failed) if failed else None
                except Exception as exc:
                    rule["last_error"] = str(exc)[:250]
                    _LOGGER.warning("PowerBackdrop schedule %s failed: %s", rule["title"], exc)
            if changed:
                await self.store.async_save({"rules": self.rules})

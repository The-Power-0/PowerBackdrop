"""Pure validation and timing logic for persistent wallpaper schedules."""
from datetime import datetime, date, timedelta
import re
import uuid
from .launcher import LAUNCHERS

MAX_SCHEDULES = 64


def _month_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}-\d{2}", value):
        raise ValueError("Season dates must use MM-DD")
    try:
        return date.fromisoformat("2000-" + value).timetuple().tm_yday
    except ValueError as exc:
        raise ValueError("Invalid season date") from exc


def season_days(start, end):
    if not start and not end:
        return set(range(1, 367))
    a, b = _month_day(start), _month_day(end)
    return set(range(a, b + 1)) if a <= b else set(range(a, 367)) | set(range(1, b + 1))


def clean_schedule(data, devices, names, existing, current=None):
    if not isinstance(data, dict):
        raise ValueError("Schedule must be an object")
    title = data.get("title", "")
    if not isinstance(title, str) or not title.strip() or len(title) > 80:
        raise ValueError("Enter a schedule name (1–80 characters)")
    targets, images = data.get("device_ids"), data.get("images")
    for items, options, label in ((targets, devices, "TV"), (images, names, "wallpaper")):
        if (not isinstance(items, list) or not items or len(items) > 100
                or any(not isinstance(x, str) for x in items)
                or len(set(items)) != len(items) or any(x not in options for x in items)):
            raise ValueError(f"Choose valid, unique {label} selections (up to 100)")
    mode = data.get("mode")
    if mode not in ("daily", "interval"):
        raise ValueError("Choose daily or interval rotation")
    enabled = data.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("Invalid enabled value")
    instant = data.get("refresh", True)
    if type(instant) is not bool:
        raise ValueError("Invalid refresh value")
    launcher = data.get("launcher", "powerlauncher")
    if launcher not in LAUNCHERS:
        raise ValueError("Choose a supported launcher")
    time = data.get("time", "08:00")
    minutes = data.get("minutes", 60)
    if not isinstance(time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError("Choose a valid daily time")
    if type(minutes) is not int or not 5 <= minutes <= 10080:
        raise ValueError("Rotation interval must be 5–10080 minutes")
    start, end = data.get("season_start", ""), data.get("season_end", "")
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("Invalid season dates")
    if bool(start) != bool(end):
        raise ValueError("Provide both season dates or leave both blank")
    days = season_days(start, end)
    for rule in existing:
        if (enabled and rule["enabled"] and rule["id"] != (current or {}).get("id")
                and set(targets).intersection(rule["device_ids"])
                and days.intersection(season_days(rule["season_start"], rule["season_end"]))):
            raise ValueError(f"Conflicts with enabled schedule: {rule['title']}")
    return {
        "id": current["id"] if current else uuid.uuid4().hex,
        "title": title.strip(), "device_ids": targets, "images": images, "mode": mode,
        "time": time, "minutes": minutes, "season_start": start, "season_end": end,
        "enabled": enabled, "refresh": instant, "launcher": launcher,
        # Editing is an explicit reset of the rotation.
        "cursor": 0, "last_run": None, "last_error": None,
    }


def is_due(rule, now: datetime) -> bool:
    """Use HA local wall clock for daily jobs and UTC elapsed time for intervals."""
    if not rule["enabled"]:
        return False
    day = date(2000, now.month, now.day).timetuple().tm_yday
    if day not in season_days(rule["season_start"], rule["season_end"]):
        return False
    last = datetime.fromisoformat(rule["last_run"]) if rule.get("last_run") else None
    if rule["mode"] == "daily":
        if now.strftime("%H:%M") < rule["time"]:
            return False
        return last is None or last.astimezone(now.tzinfo).date() != now.date()
    return last is None or now.timestamp() - last.timestamp() >= rule["minutes"] * 60

"""PowerBackdrop shared constants."""
DOMAIN = "powerbackdrop"
CONF_DEVICE_ID = "device_id"
CONF_TOKEN = "token"
CONF_RESOLUTION = "resolution"
CONF_ADB_ENTITY = "adb_entity"
CONF_WALLPAPER = "wallpaper"
NONE = "(None)"
HEADER_TOKEN = "X-PowerBackdrop-Token"
API_PATH = "/api/powerbackdrop/v1/{device_id}/wallpaper"
RESOLUTIONS = {"1080p": (1920, 1080), "4K": (3840, 2160)}
MAX_FILE_BYTES = 32 * 1024 * 1024

REFRESH_SIGNAL = f"{DOMAIN}_updated"

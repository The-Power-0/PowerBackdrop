"""Fixed, package-scoped launcher refresh commands."""
POWERLAUNCHER = (
    "am broadcast -a com.power.powerlauncher.REFRESH_WALLPAPER "
    "-n com.power.powerlauncher/com.omeda.arc.WallpaperRefreshReceiver"
)
ARC = "am broadcast -a com.omeda.arc.REFRESH_WALLPAPER -p com.omeda.arc"
LAUNCHERS = ("auto", "powerlauncher", "arc")


def refresh_command(launcher: str) -> str:
    """Choose a fixed command; never interpolate externally supplied shell text."""
    if launcher == "powerlauncher":
        return POWERLAUNCHER
    if launcher == "arc":
        return ARC
    if launcher == "auto":
        return (
            "if pm path com.power.powerlauncher | grep -q '^package:'; "
            f"then {POWERLAUNCHER}; else {ARC}; fi"
        )
    raise ValueError("Unsupported launcher")

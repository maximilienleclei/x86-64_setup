"""Install the Plasma first-login scripts from ``config/system/Plasma/updates/``.

Plasma runs each installed ``*.js`` once per user and remembers it by file
name. To change what a script does on machines where it already ran, install
it under a new name (as the weather follow-up does) instead of editing it.
"""

from util.plasma import install_plasma_update
from util.shell import HostName


def install_plasma_update_scripts(hostname: HostName) -> None:
    """Install every first-login script that applies to this host."""
    # Wallpaper: Bing Picture of the Day on all screens.
    install_plasma_update("set_bing_wallpaper.js")

    # Add Weather Report to the system tray and configure Environment Canada's
    # Toronto station. Both compact-mode and badge display are enabled so the
    # temperature appears over the widget icon.
    install_plasma_update("setup_weather_widget.js")

    # The first weather migration can finish before Plasma has materialized
    # the system-tray child applet's configuration. A versioned follow-up
    # repairs existing profiles, including profiles where the first migration
    # is already recorded as performed. v3 and v4 re-run the same script on
    # profiles that had already recorded the earlier names as complete.
    for version in ("v2", "v3", "v4"):
        install_plasma_update(
            f"setup_weather_widget_{version}.js",
            source="setup_weather_widget_followup.js",
        )

    # Keep the core battery, network, notification and brightness icons out
    # of the tray overflow.
    install_plasma_update("hide_devicenotifier.js")

    # Keep the notification icon in the main tray even when its queue is empty.
    # Otherwise Plasma treats it as passive and moves it behind the overflow
    # arrow, bringing the arrow back after notifications are cleared.
    install_plasma_update("keep_notifications_visible.js")

    # Keep the Bluetooth icon in the main tray when Bluetooth is off too.
    # Plasma marks the applet passive while it is off and moves it behind the
    # overflow arrow; pinning it to shownItems keeps it in place.
    install_plasma_update("keep_bluetooth_visible.js")

    # Keep the power-control icon in the main tray instead of the overflow.
    install_plasma_update("keep_power_management_visible.js")

    if hostname == "deck":
        # Keep the Input Method icon (the virtual keyboard's toggle) in the
        # main tray. Plasma marks it passive while the keyboard is closed and
        # moves it behind the overflow arrow; pinning it to shownItems keeps it
        # in reach on the touch screen.
        install_plasma_update("keep_input_method_visible.js")

    if hostname == "desktop":
        # Hide the Power Management applet on the desktop. Removing it from
        # the enabled tray applets keeps it out of both the panel and its
        # overflow without affecting the laptop power controls.
        install_plasma_update("hide_power_management.js")

    # Disable unused system-tray entries so Plasma has no overflow popup, and
    # remove the separate Peek at Desktop button from the panel.
    install_plasma_update("remove_unused_tray_items.js")

    # Hide Plasma's Media Player applet from the system-tray overflow. It is
    # explicitly enabled, so removing it from extraItems disables it without
    # touching visibility preferences for other tray entries.
    install_plasma_update("hide_media_controller.js")

    # Remove default pinned taskbar launchers (Dolphin, Discover, Settings).
    # Defaults are hardcoded in the taskmanager .so; override via desktop script.
    install_plasma_update("clear_taskbar_launchers.js")

    # Use the custom Kickoff variant that keeps application categories in the
    # source model but hides them from the launcher's sidebar. Replacing the
    # plugin entry in ConfigFile is not enough: the old applet is already
    # loaded when update scripts run, and Plasma can save that in-memory old
    # applet back over the config on exit. Replace the live widget instead.
    install_plasma_update("use_flat_application_launcher_replace.js")

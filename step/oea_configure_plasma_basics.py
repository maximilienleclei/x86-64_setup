from util.shell import HostName, build_path, chroot, write_file


_CRITICAL_BATTERY_LEVEL = 25
_CRITICAL_BATTERY_ACTIONS = {
    "macbook": 8,  # PowerDevil::PowerButtonAction::Shutdown
    "legion": 1,  # PowerDevil::PowerButtonAction::Sleep
    "deck": 1,  # PowerDevil::PowerButtonAction::Sleep
}


def _setup_plasma_basics(
    username: str,
    hostname: HostName,
    *,
    chroot_fn=chroot,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Configure core KDE preferences and the first-login wallpaper update."""
    # Always show hidden files in Dolphin.
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file dolphinrc "
        "--group General --key ShowHiddenFiles true"
    )

    # Numpad accented characters (XKB variant set in l_configure_hardware)
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key LayoutList us"
    )
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key VariantList numpad_accents"
    )
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key Use true"
    )

    # Dark mode
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE "
        "--key LookAndFeelPackage org.kde.breezedark.desktop"
    )
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General "
        "--key ColorScheme BreezeDark"
    )
    # Keep Dolphin's Places capacity warning bar blue even above its hard-coded
    # 95% warning threshold. KIO reads this role for the warning color.
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kdeglobals "
        "--group Colors:View --key ForegroundNegative 61,174,233"
    )

    _disable_idle_screen_lock(username, chroot_fn=chroot_fn)

    # Disable idle auto-suspend. Configure laptop lid behavior explicitly;
    # PowerDevil may otherwise inhibit logind while the session is running.
    for profile in ["AC", "Battery", "LowBattery"]:
        chroot_fn(
            f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
            f"--group {profile} --group SuspendAndShutdown "
            "--key AutoSuspendAction 0"
        )
        if hostname == "macbook":
            # Suspend is broken on this MacBook, so close-lid and power-button
            # actions must shut down instead.
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8"
            )
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key PowerButtonAction 8"
            )
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown "
                "--key InhibitLidActionWhenExternalMonitorPresent false"
            )
        elif hostname == "legion":
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 1"
            )
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown "
                "--key InhibitLidActionWhenExternalMonitorPresent false"
            )
        else:
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8"
            )

        if hostname in ("legion", "deck"):
            # Critical-battery Sleep uses the sleep mode of the active
            # PowerDevil profile. Keep it on suspend-to-RAM for every profile.
            chroot_fn(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key SleepMode 1"
            )

    _configure_critical_battery_action(
        username,
        hostname,
        chroot_fn=chroot_fn,
    )

    # Night Color (blue light filter, 2500K from 6pm to 7am)
    for key, value in (
        ("Active", "true"),
        ("Mode", "Times"),
        ("NightTemperature", "2500"),
        ("EveningBeginFixed", "1800"),
        ("MorningBeginFixed", "0700"),
    ):
        chroot_fn(
            f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor "
            f"--key {key} {value}"
        )

    # Disable sticky edges between monitors
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier "
        "--key EdgeBarrier 0"
    )
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier "
        "--key CornerBarrier false"
    )

    # Disable KDE Welcome Center on first login
    chroot_fn(
        f"sudo -u {username} kwriteconfig6 --file plasma-welcomerc "
        "--group General --key LastSeenVersion 999.0.0"
    )

    # Wallpaper: Bing Picture of the Day on all screens.
    potd_script = """\
var allDesktops = desktops();
for (var i = 0; i < allDesktops.length; i++) {
    var d = allDesktops[i];
    d.wallpaperPlugin = "org.kde.potd";
    d.currentConfigGroup = ["Wallpaper", "org.kde.potd", "General"];
    d.writeConfig("Provider", "bing");
}
"""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)
    write_file_fn(updates_dir / "set_bing_wallpaper.js", potd_script)


def _configure_critical_battery_action(
    username: str,
    hostname: HostName,
    *,
    chroot_fn=chroot,
) -> None:
    """Set the host's critical-battery action and its 25% trigger level."""
    action = _CRITICAL_BATTERY_ACTIONS.get(hostname)
    if action is None:
        return

    # PowerDevil's critical-battery notification gives the user 60 seconds
    # and a Cancel action before it performs Sleep or Shutdown.
    for key, value in (
        ("BatteryCriticalLevel", _CRITICAL_BATTERY_LEVEL),
        ("BatteryCriticalAction", action),
    ):
        chroot_fn(
            f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
            f"--group BatteryManagement --key {key} {value}"
        )


def _disable_idle_screen_lock(username: str, *, chroot_fn=chroot) -> None:
    """Keep display blanking without locking on idle or resume."""
    for key in ("Autolock", "LockOnResume"):
        chroot_fn(
            f"sudo -u {username} kwriteconfig6 --file kscreenlockerrc "
            f"--group Daemon --key {key} false"
        )

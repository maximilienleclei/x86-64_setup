import json
import logging
import shutil

from config.hosts import REPOSITORY_KWIN_HOSTS
from util.shell import PROJECT_ROOT, HostName, build_path, chroot, copy_project_file, read_project_file, write_file

logger = logging.getLogger(__name__)

# {"latitude": .., "longitude": ..}: where Night Light takes sunset and
# sunrise (git-ignored, synced by Proton Drive; rough is enough).
LOCATION = PROJECT_ROOT / "private/secrets/location.json"

# Breeze with the panel and its popups (the start menu, ...) translucent and
# unblurred, like the translucent windows (config/system/Plasma/translucent_panel/).
TRANSLUCENT_PANEL_THEME = "breeze-translucent-panel"
_TRANSLUCENT_PANEL_FILES = (
    ("metadata.json", "metadata.json"),
    ("plasmarc", "plasmarc"),
    # Plasma looks in translucent/ first while compositing, in widgets/ otherwise.
    ("panel-background.svg", "translucent/widgets/panel-background.svg"),
    ("panel-background.svg", "widgets/panel-background.svg"),
    ("dialog-background.svg", "translucent/dialogs/background.svg"),
    ("dialog-background.svg", "dialogs/background.svg"),
    # The popups of an "opaque" panel, which it is while a window is maximized
    # (config/system/Plasma/translucent_windows/).
    ("dialog-background.svg", "solid/dialogs/background.svg"),
)

# A KWin script: KDE's applications are translucent, less so over other windows
# (config/system/Plasma/translucent_windows/).
TRANSLUCENT_WINDOWS_SCRIPT = "x86-64-setup-translucent-windows"
GAME_FULLSCREEN_SCRIPT = "x86-64-setup-game-fullscreen"

# A KWin effect: only the background of those windows is translucent, not
# their text and icons (config/system/Plasma/translucent_backgrounds/).
TRANSLUCENT_BACKGROUNDS_EFFECT = "x86-64-setup-translucent-backgrounds"

IDLE_CURSOR_SECONDS = 5  # The mouse at rest this long: the pointer hidden
_CRITICAL_BATTERY_LEVEL = 25
_CRITICAL_BATTERY_ACTIONS = {
    "macbook": 8,  # PowerDevil::PowerButtonAction::Shutdown
    "legion": 1,  # PowerDevil::PowerButtonAction::Sleep
    "deck": 1,  # PowerDevil::PowerButtonAction::Sleep
}


def _setup_plasma_basics(username: str, hostname: HostName) -> None:
    """Configure KDE preferences that are plain config-file entries."""
    # The notification tray can no longer reliably infer the screen corner
    # from its nested containment after Plasma's tray changes.
    chroot(
        f"sudo -u {username} kwriteconfig6 --file plasmanotifyrc "
        "--group Notifications --key PopupPosition BottomRight"
    )

    # Always show hidden files in Dolphin.
    chroot(
        f"sudo -u {username} kwriteconfig6 --file dolphinrc "
        "--group General --key ShowHiddenFiles true"
    )

    # Numpad accented characters (XKB variant set in l_configure_hardware)
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key LayoutList us"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key VariantList numpad_accents"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout "
        "--key Use true"
    )

    # Dark mode
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE "
        "--key LookAndFeelPackage org.kde.breezedark.desktop"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General "
        "--key ColorScheme BreezeDark"
    )

    _install_translucent_panel_theme(username)
    _install_translucent_windows_script(username, hostname)
    _install_game_fullscreen_script(username)
    _install_translucent_backgrounds_effect(username)
    # The blur behind the almost solid ones: 1 to 15, KWin's own being 15.
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        "--group Effect-blur --key BlurStrength 4"
    )

    # No hover tooltips: panel, launcher, tasks, tray and widgets (Delay -1
    # turns Plasma's off), and the window title bar buttons (KWin's own).
    chroot(
        f"sudo -u {username} kwriteconfig6 --file plasmarc "
        "--group PlasmaToolTips --key Delay -- -1"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        "--group org.kde.kdecoration2 --key ShowToolTips false"
    )
    _disable_idle_screen_lock(username)
    _hide_idle_cursor(username)

    # Disable idle auto-suspend. Configure laptop lid behavior explicitly;
    # PowerDevil may otherwise inhibit logind while the session is running.
    for profile in ["AC", "Battery", "LowBattery"]:
        chroot(
            f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
            f"--group {profile} --group SuspendAndShutdown "
            "--key AutoSuspendAction 0"
        )
        if hostname == "macbook":
            # Suspend is broken on this MacBook, so close-lid and power-button
            # actions must shut down instead.
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8"
            )
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key PowerButtonAction 8"
            )
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown "
                "--key InhibitLidActionWhenExternalMonitorPresent false"
            )
        elif hostname == "legion":
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 1"
            )
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown "
                "--key InhibitLidActionWhenExternalMonitorPresent false"
            )
        else:
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8"
            )

        if hostname in ("legion", "deck"):
            # Critical-battery Sleep uses the sleep mode of the active
            # PowerDevil profile. Keep it on suspend-to-RAM for every profile.
            chroot(
                f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
                f"--group {profile} --group SuspendAndShutdown --key SleepMode 1"
            )

    _configure_critical_battery_action(
        username,
        hostname,
    )

    # Night Light (blue light filter, 2500K) from sunset to sunrise at the
    # coordinates in private/secrets/location.json, computed here: nothing is looked up
    # online. Without that file, from 6pm to 7am. Since Plasma 6.5 the schedule
    # is in knighttimerc; kwinrc keeps the filter itself.
    for key, value in (("Active", "true"), ("NightTemperature", "2500")):
        chroot(
            f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor "
            f"--key {key} {value}"
        )
    for group, key, value in _night_time():
        chroot(
            f"sudo -u {username} kwriteconfig6 --file knighttimerc --group {group} "
            f"--key {key} -- {value}"
        )

    # Disable sticky edges between monitors
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier "
        "--key EdgeBarrier 0"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier "
        "--key CornerBarrier false"
    )

    # Disable KDE Welcome Center on first login
    chroot(
        f"sudo -u {username} kwriteconfig6 --file plasma-welcomerc "
        "--group General --key LastSeenVersion 999.0.0"
    )


def _install_translucent_panel_theme(username: str) -> None:
    """Install the Plasma theme whose panel is more translucent, and use it."""
    theme = build_path(f"/usr/share/plasma/desktoptheme/{TRANSLUCENT_PANEL_THEME}")
    for source, destination in _TRANSLUCENT_PANEL_FILES:
        copy_project_file(f"config/system/Plasma/translucent_panel/{source}", theme / destination)
    # The panel while a window is maximized, as opaque as that window
    # (config/system/Plasma/translucent_windows/): the same drawing, 90 % opaque.
    panel = read_project_file("config/system/Plasma/translucent_panel/panel-background.svg")
    write_file(theme / "solid/widgets/panel-background.svg", panel.replace("opacity:0.8;", "opacity:0.9;"))
    chroot(
        f"sudo -u {username} kwriteconfig6 --file plasmarc "
        f"--group Theme --key name {TRANSLUCENT_PANEL_THEME}"
    )


def _install_game_fullscreen_script(username: str) -> None:
    """Install the KWin script that makes Windows games full screen and tells the Digital Play Interface of one
    that stays smaller (config/system/Plasma/game_fullscreen/), and enable it."""
    script = build_path(f"/usr/share/kwin/scripts/{GAME_FULLSCREEN_SCRIPT}")
    source = "config/system/Plasma/game_fullscreen"
    copy_project_file(f"{source}/metadata.json", script / "metadata.json")
    copy_project_file(f"{source}/main.js", script / "contents/code/main.js")
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        f"--group Plugins --key {GAME_FULLSCREEN_SCRIPT}Enabled true"
    )


def _install_translucent_windows_script(username: str, hostname: HostName) -> None:
    """Install the KWin script that makes KDE's applications translucent, and enable it.

    Where KWin can't blur what is behind them, they are solid over other windows.
    """
    script = build_path(f"/usr/share/kwin/scripts/{TRANSLUCENT_WINDOWS_SCRIPT}")
    source = "config/system/Plasma/translucent_windows"
    copy_project_file(f"{source}/metadata.json", script / "metadata.json")
    copy_project_file(f"{source}/main.js", script / "contents/code/main.js")
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        f"--group Plugins --key {TRANSLUCENT_WINDOWS_SCRIPT}Enabled true"
    )
    blur = "false" if hostname in REPOSITORY_KWIN_HOSTS else "true"
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        f"--group Script-{TRANSLUCENT_WINDOWS_SCRIPT} --key Blur {blur}"
    )


def _install_translucent_backgrounds_effect(username: str) -> None:
    """Build the KWin effect that keeps translucent windows' text and icons solid, and enable it.

    KWin loads a plugin only if it was built for its exact version: it is built
    here, with the new system's KWin, at every build (a few seconds). One that
    no longer builds doesn't stop the build: the windows are then translucent
    as a whole.
    """
    source = "/var/tmp/x86-64-setup-translucent-backgrounds"
    for name in ("CMakeLists.txt", "background.frag", "metadata.json", "translucent_backgrounds.cpp"):
        copy_project_file(f"config/system/Plasma/translucent_backgrounds/{name}", build_path(f"{source}/{name}"))
    for command in (
        f"cmake -G Ninja -S {source} -B {source}/build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr",
        f"cmake --build {source}/build",
        f"cmake --install {source}/build",
    ):
        if chroot(command, check=False).returncode != 0:
            logger.warning(
                "The translucent backgrounds KWin effect was not installed (%s failed): "
                "translucent windows' text and icons are translucent too", command,
            )
            break
    shutil.rmtree(build_path(source), ignore_errors=True)
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        f"--group Plugins --key {TRANSLUCENT_BACKGROUNDS_EFFECT}Enabled true"
    )


def _night_time() -> tuple[tuple[str, str, str], ...]:
    if not LOCATION.is_file():
        return (
            ("General", "Source", "Times"),
            ("Times", "SunsetStart", "18:00:00"),
            ("Times", "SunriseStart", "07:00:00"),
        )
    location = json.loads(LOCATION.read_text())
    return (
        ("General", "Source", "Location"),
        ("Location", "Automatic", "false"),
        ("Location", "Latitude", f"{float(location['latitude']):.2f}"),
        ("Location", "Longitude", f"{float(location['longitude']):.2f}"),
    )


def _configure_critical_battery_action(username: str, hostname: HostName) -> None:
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
        chroot(
            f"sudo -u {username} kwriteconfig6 --file powerdevilrc "
            f"--group BatteryManagement --key {key} {value}"
        )


def _hide_idle_cursor(username: str) -> None:
    """The pointer hidden after a few seconds without the mouse moving, while a game runs (KWin's
    Hide Cursor effect): played with a controller, a game left it over the picture. Not loaded at
    login: config/home/.local/bin/screen-profile loads it for a game, unloads it after. A move brings
    the pointer back; typing doesn't hide it."""
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Plugins --key hidecursorEnabled false")
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwinrc "
        f"--group Effect-hidecursor --key InactivityDuration {IDLE_CURSOR_SECONDS}"
    )
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Effect-hidecursor --key HideOnTyping false")


def _disable_idle_screen_lock(username: str) -> None:
    """Keep display blanking without locking on idle or resume."""
    for key in ("Autolock", "LockOnResume"):
        chroot(
            f"sudo -u {username} kwriteconfig6 --file kscreenlockerrc "
            f"--group Daemon --key {key} false"
        )

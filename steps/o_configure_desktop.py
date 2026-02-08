from __future__ import annotations
from typing import TYPE_CHECKING
from utils.hosts import get_host_config, HostConfig, DesktopConfig, DeckConfig, LaptopConfig
from utils.shell import chroot, write_file, build_path, user_home, HostName

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def o_configure_desktop(
    username: str,
    hostname: HostName,
    storage_letter: str | None,
    volume_storage: list[VolumeStorageConfig],
) -> None:
    """Configure desktop environment settings (KDE, gamemode session)."""
    host = get_host_config(hostname)
    _setup_kde_settings(username)
    _setup_dolphin_places(username, storage_letter, volume_storage)
    _setup_gamemode_sessions(host, username)
    _setup_sddm_default_session(username, host)


def _setup_sddm_default_session(username: str, host: HostConfig) -> None:
    """Configure SDDM default session via state file.

    SDDM uses /var/lib/sddm/state.conf to remember the last selected session.
    On an immutable system where this file gets wiped on boot, we bake the
    desired default into the golden image.
    """
    state_content = f"""[Last]
User={username}
Session={host.default_session}
"""
    state_path = build_path("/var/lib/sddm/state.conf")
    write_file(state_path, state_content)


def _setup_kde_settings(username: str) -> None:
    """Configure KDE Plasma settings."""
    # Dark mode
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage org.kde.breezedark.desktop")
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General --key ColorScheme BreezeDark")

    # Disable auto-suspend (don't sleep after idle time)
    chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group AC --group SuspendAndShutdown --key AutoSuspendAction 0")

    # Night Color (blue light filter, 2500K from 6pm to 7am)
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Active true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Mode Times")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key NightTemperature 2500")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key EveningBeginFixed 1800")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key MorningBeginFixed 0700")

    # Disable KDE Welcome Center on first login
    chroot(f"sudo -u {username} kwriteconfig6 --file plasmashellrc --group General --key LastSeenVersion 999.0.0")

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs)
    chroot(f"sudo -u {username} balooctl6 disable")

    # Remove default pinned taskbar launchers (Dolphin, Discover, Settings)
    chroot(f"sudo -u {username} kwriteconfig6 --file plasma-org.kde.plasma.desktop-appletsrc"
           " --group Containments --group 4 --group Applets --group 7"
           " --group Configuration --group General --key launchers ''")


def _setup_dolphin_places(
    username: str,
    storage_letter: str | None,
    volume_storage: list[VolumeStorageConfig],
) -> None:
    """Add storage mount points to Dolphin's sidebar places."""
    storage_paths: list[tuple[str, str]] = []

    if storage_letter:
        storage_paths.append((storage_letter, f"/home/{username}/local/storage/{storage_letter}"))

    for vol in volume_storage:
        mount_point = vol.mount_point
        if mount_point.startswith("~/"):
            mount_point = mount_point.replace("~/", f"/home/{username}/", 1)
        storage_paths.append((vol.label, mount_point))

    if not storage_paths:
        return

    bookmarks = ""
    for i, (label, path) in enumerate(storage_paths):
        bookmarks += f""" <bookmark href="file://{path}">
  <title>{label.upper()}</title>
  <info>
   <metadata owner="http://freedesktop.org">
    <bookmark:icon name="drive-harddisk"/>
   </metadata>
   <metadata owner="http://www.kde.org">
    <ID>storage/{i}</ID>
    <isSystemItem>false</isSystemItem>
   </metadata>
  </info>
 </bookmark>
"""

    xbel_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xbel>
<xbel xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks" xmlns:kdepriv="http://www.kde.org/kdepriv" xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">
 <info>
  <metadata owner="http://www.kde.org">
   <kde_places_version>4</kde_places_version>
  </metadata>
 </info>
{bookmarks}</xbel>
"""

    places_path = user_home(username) / ".local/share/user-places.xbel"
    write_file(places_path, xbel_content)
    chroot(f"chown {username}:{username} /home/{username}/.local/share/user-places.xbel")


def _setup_gamemode_sessions(host: HostConfig, username: str) -> None:
    """Create gamescope session(s) for SDDM based on host type."""
    if isinstance(host, DesktopConfig):
        _setup_desktop_gamemode_sessions(username)
    elif isinstance(host, LaptopConfig):
        _setup_laptop_gamemode_session(username)
    elif isinstance(host, DeckConfig):
        _setup_deck_gamemode_session()


def _setup_desktop_gamemode_sessions(username: str) -> None:
    """Create two gamescope sessions for desktop: AOC (DP-1) and TV (DP-2)."""
    launcher = f"/home/{username}/cloud/x86_system/video_game_interface/run.sh"

    # Session for AOC monitor (DP-1, 2560x1440 180Hz)
    aoc_script = f"""#!/bin/bash
# Gaming Mode (AOC) - gamescope on DP-1
# -O: Prefer output connector
# --hdr-enabled: HDR support
# --adaptive-sync: VRR support
exec gamescope -O DP-1 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-aoc"), aoc_script, mode=0o755)

    aoc_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (AOC)
Comment=Gamescope on AOC monitor (DP-1)
Exec=/usr/local/bin/gamemode-aoc
TryExec=/usr/local/bin/gamemode-aoc
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-aoc.desktop"), aoc_desktop)

    # Session for Sony TV (DP-2, 3840x2160 120Hz)
    tv_script = f"""#!/bin/bash
# Gaming Mode (TV) - gamescope on DP-2
# -O: Prefer output connector
# --hdr-enabled: HDR support
# --adaptive-sync: VRR support
exec gamescope -O DP-2 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-tv"), tv_script, mode=0o755)

    tv_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (TV)
Comment=Gamescope on Sony TV (DP-2)
Exec=/usr/local/bin/gamemode-tv
TryExec=/usr/local/bin/gamemode-tv
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-tv.desktop"), tv_desktop)


def _setup_laptop_gamemode_session(username: str) -> None:
    """Create gamescope session for laptop on native display."""
    launcher = f"/home/{username}/cloud/x86_system/video_game_interface/run.sh"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - gamescope on native display
exec gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _setup_deck_gamemode_session() -> None:
    """Create gamescope session for Steam Deck with full SteamOS flags."""
    gamemode_script = """#!/bin/bash
# Gaming Mode - Steam Deck gamescope session
# -e: Steam integration
exec gamescope -e -- steam -gamepadui -steamos3 -steamdeck
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Steam Deck gaming mode with gamescope
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)

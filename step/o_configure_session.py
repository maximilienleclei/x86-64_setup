from util.shell import chroot, write_file, build_path, user_home, HostName


def o_configure_session(
    username: str,
    hostname: HostName,
    storage_letter: str | None,
    default_session: str,
) -> None:
    """Configure session settings (KDE, gamescope, SDDM)."""
    _setup_kde_settings(username, hostname)
    _setup_dolphin_places(username, storage_letter)
    _setup_gamemode_sessions(hostname, username)
    _setup_sddm_default_session(username, default_session)
    if hostname == "deck":
        _setup_virtual_keyboard(username)


def _setup_sddm_default_session(username: str, default_session: str) -> None:
    """Configure SDDM default session via state file.

    SDDM uses /var/lib/sddm/state.conf to remember the last selected session.
    On an immutable system where this file gets wiped on boot, we bake the
    desired default into the golden image.
    """
    state_content = f"""[Last]
User={username}
Session={default_session}
"""
    state_path = build_path("/var/lib/sddm/state.conf")
    write_file(state_path, state_content)


def _setup_virtual_keyboard(username: str) -> None:
    """Configure virtual keyboard for SDDM and KDE Plasma (Steam Deck)."""
    # SDDM: enable Qt Virtual Keyboard for login/lock screen
    sddm_conf = """[General]
InputMethod=qtvirtualkeyboard
"""
    sddm_dir = build_path("/etc/sddm.conf.d")
    sddm_dir.mkdir(parents=True, exist_ok=True)
    write_file(sddm_dir / "virtualkeyboard.conf", sddm_conf)

    # KDE Plasma: enable Maliit virtual keyboard
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key VirtualKeyboardEnabled true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key InputMethod /usr/share/applications/com.github.nickvergessen.maliit-keyboard.desktop")


def _setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings."""
    # Numpad accented characters (desktop only, XKB variant set in l_configure_hardware)
    if hostname == "desktop":
        chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key LayoutList us")
        chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key VariantList numpad_accents")
        chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key Use true")

    # Dark mode
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage org.kde.breezedark.desktop")
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General --key ColorScheme BreezeDark")

    # Disable idle auto-suspend. Configure laptop lid close as suspend;
    # PowerDevil may otherwise inhibit logind while the session is running.
    for profile in ["AC", "Battery", "LowBattery"]:
        chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key AutoSuspendAction 0")
        if hostname in ("macbook", "legion"):
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key LidAction 1")
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key SleepMode 1")
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key InhibitLidActionWhenExternalMonitorPresent false")
        else:
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key LidAction 8")

    # Night Color (blue light filter, 2500K from 6pm to 7am)
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Active true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Mode Times")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key NightTemperature 2500")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key EveningBeginFixed 1800")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key MorningBeginFixed 0700")

    # Disable sticky edges between monitors
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier --key EdgeBarrier 0")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier --key CornerBarrier false")

    # Disable KDE Welcome Center on first login
    chroot(f"sudo -u {username} kwriteconfig6 --file plasma-welcomerc --group General --key LastSeenVersion 999.0.0")

    # Wallpaper: Bing Picture of the Day on all screens
    # Uses a Plasma desktop script that runs once on first login
    potd_script = """\
var allDesktops = desktops();
for (var i = 0; i < allDesktops.length; i++) {
    var d = allDesktops[i];
    d.wallpaperPlugin = "org.kde.potd";
    d.currentConfigGroup = ["Wallpaper", "org.kde.potd", "General"];
    d.writeConfig("Provider", "bing");
}
"""
    updates_dir = build_path("/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates")
    updates_dir.mkdir(parents=True, exist_ok=True)
    write_file(updates_dir / "set_bing_wallpaper.js", potd_script)

    # Hide "Disks & Devices" and keep the battery indicator in the system tray.
    hide_devicenotifier_script = """\
var allPanels = panels();
for (var i = 0; i < allPanels.length; i++) {
    var widgets = allPanels[i].widgets();
    for (var j = 0; j < widgets.length; j++) {
        var w = widgets[j];
        if (w.type === "org.kde.plasma.systemtray") {
            w.currentConfigGroup = ["General"];
            var existing = w.readConfig("hiddenItems", "");
            var items = existing ? existing.split(",") : [];
            var toHide = ["org.kde.plasma.devicenotifier", "org.kde.plasma.clipboard"];
            var changed = false;
            for (var k = 0; k < toHide.length; k++) {
                if (items.indexOf(toHide[k]) === -1) {
                    items.push(toHide[k]);
                    changed = true;
                }
            }
            if (changed) {
                w.writeConfig("hiddenItems", items.join(","));
            }

            var existingShown = w.readConfig("shownItems", "");
            var shownItems = existingShown ? existingShown.split(",") : [];
            var alwaysShown = [
                "org.kde.plasma.battery",
                "org.kde.plasma.networkmanagement"
            ];
            var hiddenChanged = false;
            var shownChanged = false;
            for (var k = 0; k < alwaysShown.length; k++) {
                var item = alwaysShown[k];
                var hiddenIndex = items.indexOf(item);
                if (hiddenIndex !== -1) {
                    items.splice(hiddenIndex, 1);
                    hiddenChanged = true;
                }
                if (shownItems.indexOf(item) === -1) {
                    shownItems.push(item);
                    shownChanged = true;
                }
            }
            if (hiddenChanged) {
                w.writeConfig("hiddenItems", items.join(","));
            }
            if (shownChanged) {
                w.writeConfig("shownItems", shownItems.join(","));
            }
        }
    }
}
"""
    write_file(updates_dir / "hide_devicenotifier.js", hide_devicenotifier_script)

    # Remove default pinned taskbar launchers (Dolphin, Discover, Settings)
    # Defaults are hardcoded in the taskmanager .so; override via desktop script
    clear_launchers_script = """\
var allPanels = panels();
for (var i = 0; i < allPanels.length; i++) {
    var widgets = allPanels[i].widgets();
    for (var j = 0; j < widgets.length; j++) {
        var w = widgets[j];
        if (w.type === "org.kde.plasma.icontasks") {
            w.currentConfigGroup = ["General"];
            w.writeConfig("launchers", "");
        }
    }
}
"""
    write_file(updates_dir / "clear_taskbar_launchers.js", clear_launchers_script)

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs)
    chroot(f"sudo -u {username} balooctl6 disable")


def _setup_dolphin_places(username: str, storage_letter: str | None) -> None:
    """Add main disk storage path to Dolphin's sidebar places.

    Generates user-places.xbel with the KDE default places plus the
    storage entry so it appears in Dolphin's sidebar on first login.
    """
    if not storage_letter:
        return

    home = f"/home/{username}"

    # KDE default places
    defaults = [
        ("Home",      f"file://{home}",               "user-home",        True),
        ("Desktop",   f"file://{home}/Desktop",        "user-desktop",     True),
        ("Documents", f"file://{home}/Documents",      "folder-documents", True),
        ("Downloads", f"file://{home}/Downloads",      "folder-downloads", True),
        ("Music",     f"file://{home}/Music",          "folder-music",     True),
        ("Pictures",  f"file://{home}/Pictures",       "folder-pictures",  True),
        ("Videos",    f"file://{home}/Videos",          "folder-videos",    True),
    ]

    bookmarks = ""
    for idx, (title, href, icon, is_system) in enumerate(defaults):
        bookmarks += _xbel_bookmark(title, href, icon, f"default/{idx}", is_system)

    # Storage entry
    storage_href = f"file://{home}/local/storage/{storage_letter}"
    bookmarks += _xbel_bookmark(storage_letter, storage_href, "drive-harddisk", "storage/0", False)

    # Hide "Recent" entries from Dolphin sidebar
    bookmarks += _xbel_bookmark("Recent Files", "recentlyused:/files",
                                "document-open-recent", "recent-files", True, hidden=True)
    bookmarks += _xbel_bookmark("Recent Locations", "recentlyused:/locations",
                                "folder-open-recent", "recent-locations", True, hidden=True)

    xbel_content = f"""\
<?xml version="1.0" encoding="UTF-8"?>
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
    chroot(f"chown {username}:{username} {home}/.local/share/user-places.xbel")


def _xbel_bookmark(
    title: str, href: str, icon: str, entry_id: str,
    is_system: bool, hidden: bool = False,
) -> str:
    """Generate a single XBEL bookmark entry."""
    system_str = "true" if is_system else "false"
    hidden_line = "\n    <IsHidden>true</IsHidden>" if hidden else ""
    return f""" <bookmark href="{href}">
  <title>{title}</title>
  <info>
   <metadata owner="http://freedesktop.org">
    <bookmark:icon name="{icon}"/>
   </metadata>
   <metadata owner="http://www.kde.org">
    <ID>{entry_id}</ID>
    <isSystemItem>{system_str}</isSystemItem>{hidden_line}
   </metadata>
  </info>
 </bookmark>
"""


def _setup_gamemode_sessions(hostname: HostName, username: str) -> None:
    """Create gamescope session(s) for SDDM based on host type."""
    if hostname == "desktop":
        _setup_desktop_gamemode_sessions(username)
    elif hostname == "macbook":
        _setup_macbook_gamemode_session(username)
    elif hostname == "legion":
        _setup_legion_gamemode_session(username)
    elif hostname == "deck":
        _setup_deck_gamemode_session(username)


def _setup_desktop_gamemode_sessions(username: str) -> None:
    """Create two gamescope sessions for desktop: AOC (DP-1) and TV (DP-2)."""
    launcher = f"/home/{username}/cloud/dropbox/video_game/interface/run.sh"

    # Session for AOC monitor (DP-1, 2560x1440 180Hz)
    aoc_script = f"""#!/bin/bash
# Gaming Mode (AOC) - gamescope on DP-1
gamescope -O DP-1 --hdr-enabled --adaptive-sync -- {launcher}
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
gamescope -O DP-2 --hdr-enabled --adaptive-sync -- {launcher}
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


def _setup_macbook_gamemode_session(username: str) -> None:
    """Create gamescope session for the MacBook on its native display."""
    launcher = f"/home/{username}/cloud/dropbox/video_game/interface/run.sh"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - gamescope on native display
gamescope -- {launcher}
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


def _setup_legion_gamemode_session(username: str) -> None:
    """Create an NVIDIA-offloaded gamescope session for the Legion."""
    launcher = f"/home/{username}/cloud/dropbox/video_game/interface/run.sh"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - NVIDIA dGPU gamescope session
prime-run gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode (NVIDIA GPU)
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _setup_deck_gamemode_session(username: str) -> None:
    """Create gamescope session for Steam Deck with custom game launcher."""
    launcher = f"/home/{username}/cloud/dropbox/video_game/interface/run.sh"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - Steam Deck gamescope session
gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Steam Deck gaming mode
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)

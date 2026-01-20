from utils.shell import chroot, write_file, build_path


def o_configure_desktop(username: str) -> None:
    """Configure desktop environment settings (KDE, gamemode session)."""
    _setup_kde_settings(username)
    _setup_gamemode_session()
    _setup_sddm_default_session()


def _setup_sddm_default_session() -> None:
    """Configure SDDM to use Plasma as the default session."""
    sddm_config = """[General]
DefaultSession=plasma.desktop
"""
    config_path = build_path("/etc/sddm.conf.d/default-session.conf")
    write_file(config_path, sddm_config)


def _setup_kde_settings(username: str) -> None:
    """Configure KDE Plasma settings."""
    # Dark mode
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage org.kde.breezedark.desktop")
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General --key ColorScheme BreezeDark")

    # Disable auto-suspend (don't sleep after idle time)
    chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group AC --group SuspendAndShutdown --key AutoSuspendAction 0")


def _setup_gamemode_session() -> None:
    """Create standalone gamescope session for SDDM (Steam Deck-style gaming mode)."""
    gamemode_script = """#!/bin/bash
# Gamemode session - launches gamescope with Steam in Big Picture mode
# This runs as a standalone session (no KDE)

# Launch gamescope with Steam in gamepad UI mode
# -e: Enable Steam integration
# -f: Fullscreen mode
exec gamescope -e -f -- steam -gamepadui -steamos3 -steamdeck
"""

    script_path = build_path("/usr/local/bin/gamemode-session")
    write_file(script_path, gamemode_script, mode=0o755)

    # Create SDDM session file (so it appears in session selector)
    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Steam Deck-style gaming mode with gamescope
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""

    session_path = build_path("/usr/share/wayland-sessions/gamemode.desktop")
    write_file(session_path, session_desktop)

from utils.hosts import get_host_config, HostConfig
from utils.shell import chroot, write_file, build_path, HostName


def o_configure_desktop(username: str, hostname: HostName) -> None:
    """Configure desktop environment settings (KDE, gamemode session)."""
    host = get_host_config(hostname)
    _setup_kde_settings(username)
    _setup_gamemode_session()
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

    # Konsole: Ctrl+C copies if selection exists, otherwise sends SIGINT; Ctrl+V pastes
    chroot(f"sudo -u {username} kwriteconfig6 --file konsolerc --group Shortcuts --key edit_copy_contextual 'Ctrl+C'")
    chroot(f"sudo -u {username} kwriteconfig6 --file konsolerc --group Shortcuts --key edit_paste 'Ctrl+V'")

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs)
    chroot(f"sudo -u {username} balooctl6 disable")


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

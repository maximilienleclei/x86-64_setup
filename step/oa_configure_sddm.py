from pathlib import Path

from util.shell import chroot, write_file, build_path, HostName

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


def _setup_sddm_autologin(username: str, default_session: str) -> None:
    """Start the configured user's desktop immediately after boot unlock."""
    autologin_content = f"""[Autologin]
User={username}
Session={Path(default_session).name}
"""
    sddm_dir = build_path("/etc/sddm.conf.d")
    sddm_dir.mkdir(parents=True, exist_ok=True)
    write_file(sddm_dir / "autologin.conf", autologin_content)


def _setup_virtual_keyboard(username: str) -> None:
    """Configure virtual keyboard for SDDM and KDE Plasma (Steam Deck)."""
    # SDDM: enable Qt Virtual Keyboard for login/lock screen
    sddm_conf = """[General]
InputMethod=qtvirtualkeyboard
"""
    sddm_dir = build_path("/etc/sddm.conf.d")
    sddm_dir.mkdir(parents=True, exist_ok=True)
    write_file(sddm_dir / "virtualkeyboard.conf", sddm_conf)

    # KDE Plasma: enable the repository-provided Plasma virtual keyboard
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key VirtualKeyboardEnabled true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key InputMethod /usr/share/applications/org.kde.plasma.keyboard.desktop")

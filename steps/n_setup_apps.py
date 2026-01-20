from utils.shell import chroot, chroot_user, write_file, user_home, HostName
from utils.hosts import get_host_config, DesktopConfig


def n_setup_apps(username: str, hostname: HostName) -> None:
    """Setup application-specific configurations (maestral, shadps4, jellyfin)."""
    host = get_host_config(hostname)

    _setup_maestral(username)
    _setup_shadps4(username)

    if isinstance(host, DesktopConfig):
        _setup_jellyfin(username)


def _setup_maestral(username: str) -> None:
    """Create venv, install maestral, and setup systemd user service."""
    home = user_home(username)

    # Create venv and install maestral packages
    chroot_user(f"python -m venv /home/{username}/venv", username)
    chroot_user(f"/home/{username}/venv/bin/pip install maestral==1.9.5 maestral_qt==1.9.5", username)

    # Create systemd user service for maestral_qt
    service_content = f"""[Unit]
Description=Maestral Dropbox client with Qt GUI
After=plasma-core.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=/home/{username}/venv/bin/maestral_qt
Restart=on-failure
RestartSec=5

[Install]
WantedBy=plasma-workspace.target
"""

    service_path = home / ".config/systemd/user/maestral.service"
    write_file(service_path, service_content)
    chroot(f"chown {username}:{username} /home/{username}/.config/systemd/user/maestral.service")


def _setup_shadps4(username: str) -> None:
    """Download and setup ShadPS4Plus AppImage."""
    home = user_home(username)
    zip_url = "https://github.com/AzaharPlus/shadPS4Plus/releases/download/SHAD_PS4_PLUS_0_12_0_A/ShadPs4Plus-0.12.0-A-linux.zip"
    zip_path = f"/home/{username}/Downloads/ShadPs4Plus-0.12.0-A-linux.zip"

    # Ensure Downloads directory exists
    chroot(f"mkdir -p /home/{username}/Downloads")
    chroot(f"curl -L {zip_url} -o {zip_path}")
    chroot(f"unzip -o {zip_path} -d /usr/local/bin/")
    chroot(f"rm {zip_path}")

    chroot("chmod +x /usr/local/bin/shadps4plus.AppImage")

    desktop_content = """[Desktop Entry]
Type=Application
Name=ShadPS4
Exec=/usr/local/bin/shadps4plus.AppImage
Icon=application-x-executable
Categories=Game;Emulator;
"""

    desktop_path = home / ".local/share/applications/shadps4.desktop"
    write_file(desktop_path, desktop_content)
    chroot(f"chown -R {username}:{username} /home/{username}/.local")


def _setup_jellyfin(username: str) -> None:
    """Setup Jellyfin media server as a systemd user service."""
    home = user_home(username)

    # Create systemd user service for Jellyfin server
    service_content = f"""[Unit]
Description=Jellyfin Media Server
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/jellyfin --webdir /usr/share/jellyfin/web --datadir /home/{username}/.local/share/jellyfin --configdir /home/{username}/.config/jellyfin --cachedir /home/{username}/.cache/jellyfin
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""

    service_path = home / ".config/systemd/user/jellyfin.service"
    write_file(service_path, service_content)

    # Enable by creating symlink manually (systemctl --user enable doesn't work in chroot)
    wants_dir = home / ".config/systemd/user/default.target.wants"
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "jellyfin.service"
    symlink_path.symlink_to("../jellyfin.service")

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")

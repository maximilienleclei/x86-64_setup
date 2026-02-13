import logging
from pathlib import Path
from util.shell import run_cmd, chroot, user_home, HostName

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).parent.parent

# Maps .desktop file stem to its pacman package name
_DESKTOP_PACKAGE_MAP: dict[str, str] = {
    "Brave": "brave-bin",
    "Cemu": "cemu",
    "Dolphin": "dolphin-emu",
    "DuckStation": "duckstation-qt-bin",
    "mGBA": "mgba-qt",
    "Nextcloud": "nextcloud-client",
    "PCSX2": "pcsx2",
    "ProtonVPN": "proton-vpn-gtk-app",
    "qBittorrent": "qbittorrent",
    "RPCS3": "rpcs3-bin",
    "Ryujinx": "ryujinx",
    "ShadPS4": "shadps4-qtlauncher-pre-release-bin",
    "Steam": "steam",
    "VSCodium": "vscodium-bin",
}


def _remove_uninstalled_desktop_files(username: str) -> None:
    """Remove .desktop files whose packages are not installed in the chroot."""
    apps_dir = user_home(username) / ".local/share/applications"
    for desktop_file in apps_dir.glob("*.desktop"):
        package = _DESKTOP_PACKAGE_MAP.get(desktop_file.stem)
        if package is None:
            continue
        result = chroot(f"pacman -Q {package}", exit_on_non_zero_returncode=False)
        if result.returncode != 0:
            desktop_file.unlink()
            logger.info(f"Removed {desktop_file.name} ({package} not installed)")


def m_copy_home_files(username: str, hostname: HostName) -> None:
    """Copy pre-configured home files to user's home directory."""
    home_file_dir = PROJECT_ROOT / "home_file"
    home = user_home(username)

    # Copy home files for all machines
    run_cmd(f"cp -r {home_file_dir}/all/. {home}/")

    # Copy hostname-specific home files (overwrites if exists)
    host_home_file = home_file_dir / hostname
    if host_home_file.exists():
        run_cmd(f"cp -r {host_home_file}/. {home}/")

    # Remove desktop files for packages not installed on this host
    _remove_uninstalled_desktop_files(username)

    # Fix ownership
    chroot(f"chown -R {username}:{username} /home/{username}")

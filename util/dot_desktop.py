import logging
from pathlib import Path
from typing import Callable
from util.shell import CommandInfo

logger = logging.getLogger(__name__)

# Maps .desktop file stems to their pacman package names. Applications
# managed as containers are intentionally not listed here.
DESKTOP_PACKAGE_MAP: dict[str, str] = {
    "Brave": "brave-bin",
    "Apollo": "apollo",
    "Cemu": "cemu-bin",
    "Dolphin": "dolphin-emu",
    "DuckStation": "duckstation-qt-bin",
    "forticlient": "forticlient-vpn",
    "KDEConnect": "kdeconnect",
    "Ludusavi": "ludusavi-bin",
    "Moonlight": "moonlight-qt",
    "mGBA": "mgba-qt",
    "Nextcloud": "nextcloud-client",
    "PCSX2": "pcsx2",
    "ProtonPass": "proton-pass-bin",
    "ProtonVPN": "proton-vpn-gtk-app",
    "Signal": "signal-desktop",
    "RetroArch": "retroarch",
    "RPCS3": "rpcs3-bin",
    "Ryujinx": "ryujinx",
    "ShadPS4": "shadps4-qtlauncher-pre-release-bin",
    "Nicotine+": "nicotine-plus-git",
    "Steam": "steam",
    "VSCodium": "vscodium-bin",
    "WeChat": "wechat-bin",
}


def remove_uninstalled_desktop_files(
    apps_dir: Path,
    run: Callable[..., CommandInfo],
) -> None:
    """Remove .desktop files whose packages are not installed.

    Args:
        apps_dir: Path to the applications directory containing .desktop files.
        run: Command runner that accepts (command, exit_on_non_zero_returncode).
             Use chroot for build-time, run_cmd for live system.
    """
    for desktop_file in apps_dir.glob("*.desktop"):
        package = DESKTOP_PACKAGE_MAP.get(desktop_file.stem)
        if package is None:
            continue
        result = run(f"pacman -Q {package}", exit_on_non_zero_returncode=False)
        if result.returncode != 0:
            desktop_file.unlink()
            logger.info(f"Removed {desktop_file.name} ({package} not installed)")

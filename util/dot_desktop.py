import logging
from pathlib import Path
from typing import Callable
from config.apps import launcher_packages
from util.shell import CommandInfo

logger = logging.getLogger(__name__)

# Maps our launcher stems (home_file/*/.local/share/applications/<stem>.desktop)
# to the package each one needs. Derived from ``launcher``/``package`` in
# config/apps.py; edit the registry, not this value.
DESKTOP_PACKAGE_MAP: dict[str, str] = launcher_packages()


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

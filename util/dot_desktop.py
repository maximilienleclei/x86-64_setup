import logging
import os
from pathlib import Path
from typing import Callable

from config.apps import HIDDEN_MENU_ENTRIES, launcher_packages
from util.shell import CommandInfo, write_file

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


# Relative to the home directory.
HIDDEN_MENU_PATH = ".config/menus/applications-merged/arch-setup-hidden.menu"

# Every submenu of the KDE application menu. An exclusion only works inside
# the submenu that would show the entry, so the same list goes into each one.
_MENU_CATEGORIES = (
    "Development",
    "Internet",
    "Multimedia",
    "System",
    "Utilities",
    "Help",
    "Settings",
    "Graphics",
    "Office",
    "Games",
    "Education",
)


def render_hidden_menu() -> str:
    """Render the menu file that hides ``HIDDEN_MENU_ENTRIES`` (config/apps.py)."""
    excludes = "".join(
        f"      <Filename>{name}</Filename>\n" for name in HIDDEN_MENU_ENTRIES
    )
    submenus = "".join(
        f"  <Menu>\n    <Name>{category}</Name>\n    <Exclude>\n"
        f"{excludes}    </Exclude>\n  </Menu>\n"
        for category in _MENU_CATEGORIES
    )
    return (
        '<!DOCTYPE Menu PUBLIC "-//freedesktop//DTD Menu 1.0//EN"\n'
        ' "http://www.freedesktop.org/standards/menu-spec/menu-1.0.dtd">\n'
        "<!-- Hide launcher entries without touching the system .desktop files, so\n"
        "     mime handlers and global shortcuts (e.g. the emoji selector) keep working.\n"
        "     Exclusions must be repeated per submenu because each has its own Include rules. -->\n"
        "<Menu>\n  <Name>Applications</Name>\n"
        f"{submenus}</Menu>\n"
    )


def install_hidden_menu(home: Path) -> None:
    """Write the hidden-entries menu into ``home``, owned like ``home``."""
    menu_path = home / HIDDEN_MENU_PATH
    write_file(menu_path, render_hidden_menu())
    # Callers run as root; the file and any directory created for it must
    # belong to the user.
    owner = home.stat()
    path = menu_path
    while path != home:
        os.chown(path, owner.st_uid, owner.st_gid)
        path = path.parent

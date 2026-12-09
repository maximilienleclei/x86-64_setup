"""KDE Plasma preferences.

* ``oea`` settings written with kwriteconfig6 (theme, power, night colour)
* ``oeb`` first-login scripts for panel, tray, widgets and wallpaper
  (the scripts themselves are in ``config/system/Plasma/updates/``)

See doc/RECIPES.md, "Change a KDE Plasma setting".
"""

from build.oea_configure_plasma_basics import (
    _disable_idle_screen_lock,
    _setup_plasma_basics,
)
from build.oeb_install_plasma_updates import install_plasma_update_scripts
from util.shell import HostName, chroot

__all__ = ["_disable_idle_screen_lock", "setup_kde_settings"]


def setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings through focused child modules."""
    _setup_plasma_basics(username, hostname)
    install_plasma_update_scripts(hostname)

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs).
    chroot(f"sudo -u {username} balooctl6 disable")

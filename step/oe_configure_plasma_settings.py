"""KDE Plasma preferences.

* ``oea`` kwriteconfig6 settings (theme, power, night colour, wallpaper)
* ``oeb`` weather widget first-login scripts
* ``oec``/``oed``/``oee`` system-tray contents
* ``oef`` taskbar launchers and the flat application menu

To add a simple preference, add a ``kwriteconfig6`` call to
``step/oea_configure_plasma_basics.py``.
"""

from step.oea_configure_plasma_basics import (
    _disable_idle_screen_lock,
    _setup_plasma_basics,
)
from step.oeb_configure_plasma_weather import _setup_plasma_weather
from step.oec_configure_plasma_tray import _setup_core_tray_visibility
from step.oed_clean_plasma_tray import _setup_tray_cleanup
from step.oee_configure_kdeconnect_tray import _setup_kdeconnect_tray_visibility
from step.oef_configure_plasma_launchers import _setup_plasma_launchers
from util.shell import HostName, chroot

__all__ = ["_disable_idle_screen_lock", "_setup_kde_settings"]


def _setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings through focused child modules."""
    _setup_plasma_basics(username, hostname)
    _setup_plasma_weather()
    _setup_core_tray_visibility()
    _setup_tray_cleanup(hostname)
    _setup_kdeconnect_tray_visibility()
    _setup_plasma_launchers()

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs).
    chroot(f"sudo -u {username} balooctl6 disable")

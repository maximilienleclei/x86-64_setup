"""Plasma panel: keep the taskbar on the right screen and repair it if lost.

* ``oca`` waits for the display layout to settle before plasmashell starts
* ``occ`` the runtime repair command ``x86-64-setup-plasma-panel``
* ``ocd`` the user service that runs the repair at login

The installed scripts are in ``config/system/Plasma/``.
"""

from build.oca_configure_plasma_display import setup_plasma_display_order
from build.occ_install_plasma_panel_repair import install_plasma_panel_repair
from build.ocd_install_plasma_panel_service import install_plasma_panel_service
from util.shell import HostName


def setup_plasma_panel_repair(hostname: HostName) -> None:
    """Configure Plasma display ordering and idempotent panel repair."""
    setup_plasma_display_order(hostname)
    install_plasma_panel_repair(hostname)
    install_plasma_panel_service()

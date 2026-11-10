"""Plasma panel: keep the taskbar on the right screen and repair it if lost.

* ``oca`` waits for the display layout to settle before plasmashell starts
* ``ocb`` JavaScript that creates / health-checks the panel
* ``occ`` the runtime repair command ``arch-setup-plasma-panel``
* ``ocd`` the user service that runs the repair at login
"""

from step.oca_configure_plasma_display import _setup_plasma_display_order
from step.occ_install_plasma_panel_repair import _install_plasma_panel_repair
from step.ocd_install_plasma_panel_service import _install_plasma_panel_service
from util.shell import HostName


def _setup_plasma_panel_repair(hostname: HostName) -> None:
    """Configure Plasma display ordering and idempotent panel repair."""
    _setup_plasma_display_order(hostname)
    _install_plasma_panel_repair(hostname)
    _install_plasma_panel_service()

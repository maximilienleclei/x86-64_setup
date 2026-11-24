"""Supported hosts and the host groups that more than one step relies on.

This module must stay import-free (other than typing) so that anything can
import it.

Adding a host: see "Add a host" in docs/RECIPES.md.

Host groups listed here exist because *several* steps need the same answer
(for example, one step enables a service and another installs its wrapper).
A condition used by a single step stays next to that step; the orchestrators
``step/l_configure_hardware.py``, ``step/n_setup_apps.py`` and
``step/o_configure_session.py`` are the readable "what runs on which host"
tables.
"""

from typing import Literal, get_args

HostName = Literal["desktop", "macbook", "deck", "legion"]

#: Every supported hostname; each has a ``config/host/<name>.toml``.
HOSTS: tuple[str, ...] = get_args(HostName)

#: Hosts with the ``forticlient-vpn`` package in their host TOML.
#: (``tests/test_registry.py`` checks that the two stay in sync.)
FORTICLIENT_HOSTS = frozenset({"desktop", "macbook", "legion"})

#: Hosts that try the Proton Drive client (``proton-drive-for-linux`` and its
#: state directories are in their host TOML; ``tests/test_proton_drive.py``).
PROTON_DRIVE_HOSTS = frozenset({"desktop", "legion"})

#: Hosts that run the Tailscale daemon and tray.
TAILSCALE_HOSTS = frozenset(HOSTS)

#: Display connector that must hold the Plasma panel; hosts not listed use
#: whichever screen Plasma considers primary.
PLASMA_PANEL_OUTPUT: dict[str, str] = {"desktop": "DP-1"}

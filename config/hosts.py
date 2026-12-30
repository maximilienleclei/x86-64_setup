"""Supported hosts and the host groups that more than one step relies on.

This module must stay import-free (other than typing) so that anything can
import it.

Adding a host: see "Add a host" in doc/RECIPES.md.

Host groups listed here exist because *several* steps need the same answer
(for example, one step enables a service and another installs its wrapper).
A condition used by a single step stays next to that step; the orchestrators
``build/l_configure_hardware.py``, ``build/n_setup_apps.py`` and
``build/o_configure_session.py`` are the readable "what runs on which host"
tables.
"""

from typing import Literal, get_args

HostName = Literal["desktop", "macbook", "deck", "legion"]

#: Every supported hostname; each has a ``config/host/<name>/<name>.toml``.
HOSTS: tuple[str, ...] = get_args(HostName)


#: Hosts that run the Tailscale daemon and tray.
TAILSCALE_HOSTS = frozenset(HOSTS)

#: Display connector that must hold the Plasma panel; hosts not listed use
#: whichever screen Plasma considers primary.
PLASMA_PANEL_OUTPUT: dict[str, str] = {"desktop": "DP-1"}

#: Hosts that keep the repositories' KWin, without this setup's patches
#: (building KWin takes hours there): it can't blur what is behind a window.
REPOSITORY_KWIN_HOSTS = frozenset({"macbook"})

#: Hosts whose Windows games get the newest upscaler of their graphics card through
#: Proton, and which one: "dlss" (NVIDIA's DLSS in place of the game's older one) or
#: "fsr4" (AMD's FSR 4 in place of FSR 3.1, and through OptiScaler in place of DLSS
#: in a game without FSR 3.1). The build fills Proton's cache with those files
#: (config/app/Proton/upscalers.py), the Digital Play Interface turns them on
#: (its play/upscalers.py).
UPSCALER_UPGRADES: dict[str, str] = {"legion": "dlss", "desktop": "fsr4"}

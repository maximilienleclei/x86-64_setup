"""Battery care for the laptops and the Deck.

This module only gathers the battery functions that
``step/l_configure_hardware.py`` calls; each one lives in its own ``la?_``
module:

* ``laa`` boot-time 80% charge limit (Legion, Deck)
* ``lab`` graphical 80%/100% charge switch
* ``lac``-``lae`` Apple battery driver (MacBook)
* ``laf`` TLP power profile (MacBook)
"""

from step.laa_setup_battery_limits import _setup_battery_charge_limit
from step.lab_install_battery_launcher import _install_battery_charge_launcher
from step.lad_setup_apple_battery import _setup_apple_battery
from step.lae_patch_apple_btf import _patch_tlp_macbook_plugin
from step.laf_setup_tlp import _setup_tlp

__all__ = [
    "_install_battery_charge_launcher",
    "_patch_tlp_macbook_plugin",
    "_setup_apple_battery",
    "_setup_battery_charge_limit",
    "_setup_tlp",
]

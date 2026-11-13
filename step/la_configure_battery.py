"""Battery care for the laptops and the Deck.

This module only gathers the battery functions that
``step/l_configure_hardware.py`` calls; each one lives in its own ``la?_``
module:

* ``laa`` boot-time 80% charge limit (Legion, Deck)
* ``lab`` graphical 80%/100% charge switch
* ``lac``-``lae`` Apple battery driver (MacBook)
* ``laf`` TLP power profile (MacBook)
"""

from step.laa_setup_battery_limits import setup_battery_charge_limit
from step.lab_install_battery_launcher import install_battery_charge_launcher
from step.lad_setup_apple_battery import setup_apple_battery
from step.lae_patch_apple_btf import patch_tlp_macbook_plugin
from step.laf_setup_tlp import setup_tlp

__all__ = [
    "install_battery_charge_launcher",
    "patch_tlp_macbook_plugin",
    "setup_apple_battery",
    "setup_battery_charge_limit",
    "setup_tlp",
]

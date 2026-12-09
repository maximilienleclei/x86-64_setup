"""Battery care for the laptops and the Deck.

This module only gathers the battery functions that
``build/l_configure_hardware.py`` calls; each one lives in its own ``la?_``
module:

* ``laa`` boot-time 80% charge limit (Legion, Deck)
* ``lab`` graphical 80%/100% charge switch
* ``lac``-``lae`` Apple battery driver (MacBook)
* ``laf`` TLP power profile (MacBook)
"""

from build.laa_setup_battery_limits import setup_battery_charge_limit
from build.lab_install_battery_launcher import install_battery_charge_launcher
from build.lad_setup_apple_battery import setup_apple_battery
from build.lae_patch_apple_btf import patch_tlp_macbook_plugin
from build.laf_setup_tlp import setup_tlp

__all__ = [
    "install_battery_charge_launcher",
    "patch_tlp_macbook_plugin",
    "setup_apple_battery",
    "setup_battery_charge_limit",
    "setup_tlp",
]

"""Step l: hardware. This function shows which hardware setup runs on which host."""

import step.la_configure_battery as battery
import step.lb_configure_desktop_io as desktop_io
import step.lc_configure_keyboard as keyboard
import step.ld_configure_logind as logind
import step.le_configure_legion_gpu as legion_gpu
from util.shell import HostName


def l_configure_hardware(hostname: HostName, kernel: str | None = None) -> None:
    """Configure hardware settings, including native battery care controls."""
    desktop_io._setup_sysctl_io_tuning()
    desktop_io._setup_ananicy_qbittorrent()
    keyboard._setup_numpad_xkb()
    desktop_io._setup_tailscale_proton_route()

    if hostname == "desktop":
        desktop_io._disable_internal_bt()
        desktop_io._disable_external_wifi()
        desktop_io._disable_external_autosuspend()
        desktop_io._setup_rtw89_fw_fix()
        logind._setup_power_button_logind()

    if hostname == "macbook":
        if not kernel:
            raise RuntimeError("MacBook hardware setup requires the configured kernel name")
        battery._setup_apple_battery(kernel)
        battery._patch_tlp_macbook_plugin()
        battery._setup_tlp()
        logind._setup_macbook_logind()

    if hostname == "legion":
        logind._setup_laptop_logind()
        legion_gpu.setup_nvidia_ac_power()

    if hostname == "deck":
        logind._setup_power_button_logind()

    if hostname in ("legion", "deck"):
        battery._setup_battery_charge_limit(hostname)

    if hostname in ("macbook", "legion", "deck"):
        battery._install_battery_charge_launcher()

"""Step l: hardware. This function shows which hardware setup runs on which host."""

import build.la_configure_battery as battery
import build.lb_configure_desktop_io as desktop_io
import build.lc_configure_keyboard as keyboard
import build.ld_configure_logind as logind
import build.le_configure_legion_gpu as legion_gpu
import build.lf_configure_deck_gpu_memory as deck_gpu_memory
import build.lg_watch_deck_steam_button as deck_steam_button
import build.lh_pair_joycons as joycon_pairs
from util.shell import HostName


def l_configure_hardware(hostname: HostName, kernel: str | None = None) -> None:
    """Configure hardware settings, including native battery care controls."""
    desktop_io.setup_sysctl_io_tuning()
    desktop_io.setup_ananicy_qbittorrent()
    keyboard.setup_numpad_xkb()
    desktop_io.setup_tailscale_proton_route()
    joycon_pairs.setup_joycon_pairs()

    if hostname == "desktop":
        desktop_io.disable_internal_bt()
        desktop_io.keep_bt_dongle_awake()
        desktop_io.setup_oddor_handbrake()
        desktop_io.setup_rtw89_fw_fix()
        desktop_io.setup_wifi_powersave_off(hostname)
        logind.setup_power_button_logind()

    if hostname == "macbook":
        if not kernel:
            raise RuntimeError("MacBook hardware setup requires the configured kernel name")
        battery.setup_apple_battery(kernel)
        battery.patch_tlp_macbook_plugin()
        battery.setup_tlp()
        logind.setup_macbook_logind()

    if hostname == "legion":
        logind.setup_laptop_logind()
        legion_gpu.setup_nvidia_ac_power()
        legion_gpu.setup_dynamic_boost()
        legion_gpu.let_user_set_power_mode()
        desktop_io.setup_wifi_powersave_off(hostname)
        desktop_io.setup_bt_scan_resync()

    if hostname == "deck":
        logind.setup_power_button_logind()
        deck_gpu_memory.setup_deck_gpu_memory()
        deck_steam_button.setup_steam_button()

    if hostname in ("legion", "deck"):
        battery.setup_battery_charge_limit(hostname)

    if hostname in ("macbook", "legion", "deck"):
        battery.install_battery_charge_launcher()

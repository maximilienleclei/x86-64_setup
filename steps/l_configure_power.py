import logging

from utils.shell import write_file, build_path, HostName
from utils.hosts import get_host_config, HostConfig, Laptop13Config, DeckConfig

log = logging.getLogger(__name__)


def l_configure_power(hostname: HostName) -> None:
    """Configure power management settings (TLP, sysctl IO tuning, logind)."""
    host = get_host_config(hostname)

    _setup_tlp(host)
    _setup_sysctl_io_tuning()
    _disable_internal_bt(host)
    _setup_rtw89_fw_fix(host)
    _setup_logind(host)


def _setup_tlp(host: HostConfig) -> None:
    """Configure TLP power management for laptop13."""
    if not host.needs_tlp:
        return

    # Only Laptop13Config has tlp_config
    if isinstance(host, Laptop13Config):
        tlp_path = build_path("/etc/tlp.d/01-battery-sag-prevention.conf")
        write_file(tlp_path, host.tlp_config)



def _setup_sysctl_io_tuning() -> None:
    """Configure sysctl dirty page writeback for HDD-heavy workloads.

    Aggressive flushing prevents IO starvation when Steam/qBittorrent
    download to HDDs. Works alongside CachyOS default BFQ scheduler +
    ionice idle class (io-deprioritize script).
    Previously tried kyber scheduler for HDDs — it reduced write stalls
    but doesn't support ionice priorities, so interactive apps were still
    starved during heavy downloads.
    """
    sysctl_content = """# Dirty page writeback tuning — prevent HDD downloads from starving IO
# Complements BFQ scheduler (CachyOS default) + ionice idle class
vm.dirty_bytes = 67108864
vm.dirty_background_bytes = 16777216
vm.dirty_expire_centisecs = 1000
vm.dirty_writeback_centisecs = 100
"""
    sysctl_path = build_path("/etc/sysctl.d/90-io-writeback.conf")
    write_file(sysctl_path, sysctl_content)


def _disable_internal_bt(host: HostConfig) -> None:
    """Disable Bluetooth on the RTL8852CE combo card via udev.

    The combo card shares its PCIe bus between WiFi and BT. Heavy WiFi
    traffic (e.g. game downloads) starves the BT controller, causing audio
    drops. An external USB BT dongle is used instead.

    This deauthorizes the card's USB BT interface (0bda:0852), preventing
    the kernel from initializing it. WiFi (PCIe) is unaffected.
    """
    if not host.needs_disable_internal_bt:
        return

    udev_rule = """# Disable Bluetooth on RTL8852CE combo card — use external USB dongle instead.
# The combo card's shared PCIe bus causes BT drops during heavy WiFi traffic.
ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="0bda", ATTR{idProduct}=="0852", ATTR{authorized}="0"
"""
    udev_path = build_path("/etc/udev/rules.d/61-disable-internal-bt.rules")
    write_file(udev_path, udev_rule)


def _setup_rtw89_fw_fix(host: HostConfig) -> None:
    """Remove problematic rtw8852c firmware that causes BT disconnects.

    The fw-1.bin firmware has broken WiFi/BT coexistence tables that cause
    Bluetooth headphone disconnects every 1-5 minutes on the RTL8852CE combo card.
    Removing it forces fallback to the stable fw-2.bin.
    See: https://bugzilla.redhat.com/show_bug.cgi?id=2349675

    Tried and ruled out:
    - USB autosuspend udev rule for BT adapter (0bda:0852) — wrong layer
    - rtw89_core disable_ps_mode=Y modprobe config — didn't help
    - Pinning WiFi to 5 GHz band — reduced but didn't fix
    """
    if not host.needs_rtw89_fw_fix:
        return

    bad_fw = build_path("/lib/firmware/rtw89/rtw8852c_fw-1.bin.zst")
    if bad_fw.exists():
        bad_fw.unlink()
        log.info("Removed problematic firmware: %s", bad_fw)


def _setup_logind(host: HostConfig) -> None:
    """Configure systemd-logind (power button behavior)."""
    if isinstance(host, DeckConfig):
        logind_dir = build_path("/etc/systemd/logind.conf.d")
        logind_dir.mkdir(parents=True, exist_ok=True)
        write_file(logind_dir / "power-button.conf", host.logind_config)

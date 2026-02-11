import logging

from utils.shell import write_file, build_path, HostName
from utils.hosts import get_host_config, HostConfig, Laptop13Config, DeckConfig

log = logging.getLogger(__name__)


def l_configure_power(hostname: HostName) -> None:
    """Configure power management settings (TLP, IO scheduler, logind)."""
    host = get_host_config(hostname)

    _setup_tlp(host)
    _setup_io_scheduler(host)
    _setup_sysctl_io_tuning(host)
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


def _setup_io_scheduler(host: HostConfig) -> None:
    """Configure IO scheduler via udev rules."""
    if host.io_scheduler_udev_rule:
        udev_path = build_path("/etc/udev/rules.d/60-ioschedulers.rules")
        write_file(udev_path, host.io_scheduler_udev_rule)


def _setup_sysctl_io_tuning(host: HostConfig) -> None:
    """Configure sysctl dirty page writeback for HDD-heavy workloads."""
    if host.sysctl_io_tuning:
        sysctl_path = build_path("/etc/sysctl.d/90-io-writeback.conf")
        write_file(sysctl_path, host.sysctl_io_tuning)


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

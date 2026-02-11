from utils.shell import write_file, build_path, HostName
from utils.hosts import get_host_config, HostConfig, Laptop13Config, DeckConfig


def l_configure_power(hostname: HostName) -> None:
    """Configure power management settings (TLP, IO scheduler, logind)."""
    host = get_host_config(hostname)

    _setup_tlp(host)
    _setup_io_scheduler(host)
    _setup_wifi_bt_coex(host)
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
        udev_path = build_path("/etc/udev/rules.d/60-io-scheduler.rules")
        write_file(udev_path, host.io_scheduler_udev_rule)


def _setup_wifi_bt_coex(host: HostConfig) -> None:
    """Disable WiFi power save to fix WiFi/BT coexistence on combo cards."""
    if host.wifi_bt_coex_modprobe:
        modprobe_path = build_path("/etc/modprobe.d/rtw89-coex.conf")
        write_file(modprobe_path, host.wifi_bt_coex_modprobe)


def _setup_logind(host: HostConfig) -> None:
    """Configure systemd-logind (power button behavior)."""
    if isinstance(host, DeckConfig):
        logind_dir = build_path("/etc/systemd/logind.conf.d")
        logind_dir.mkdir(parents=True, exist_ok=True)
        write_file(logind_dir / "power-button.conf", host.logind_config)

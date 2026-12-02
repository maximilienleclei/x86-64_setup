"""Connect the Arch live environment before a fresh install."""

import getpass
import logging
import shutil
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

logger = logging.getLogger(__name__)

_NETWORK_CHECK_TIMEOUT = 5
_NETWORK_WAIT_TIMEOUT = 90
_NETWORK_CONNECT_ATTEMPTS = 2
_FALLBACK_DNS_SERVERS = ("1.1.1.1", "8.8.8.8")
_NETWORK_TEST_URLS = (
    "https://chatgpt.com/codex/install.sh",
    "https://archlinux.org/",
)
_RTW89_BAD_FIRMWARE = Path("/lib/firmware/rtw89/rtw8852c_fw-1.bin.zst")
_NETWORKMANAGER_CONNECTION_PREFIX = "x86-64-setup-live-"


def _run_quiet(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a live-environment command without logging its arguments."""
    try:
        return subprocess.run(
            list(command),
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as error:
        # Keep network recovery best-effort if an optional live-image command
        # is unavailable. The final connectivity check still decides whether
        # installation may proceed.
        logger.debug("Live network helper command was unavailable: %s", error)
        return subprocess.CompletedProcess(list(command), 127, "", str(error))


def _command_available(command: str) -> bool:
    return shutil.which(command) is not None


def _use_networkmanager() -> bool:
    return _command_available("nmcli")


def _network_is_reachable() -> bool:
    # HTTPS is the most useful probe because the installer and Codex both need
    # working DNS, routing, and TCP/TLS—not merely an associated Wi-Fi radio.
    if _command_available("curl"):
        for url in _NETWORK_TEST_URLS:
            result = _run_quiet(
                (
                    "curl",
                    "--ipv4",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--location",
                    "--connect-timeout",
                    str(_NETWORK_CHECK_TIMEOUT),
                    "--max-time",
                    str(_NETWORK_CHECK_TIMEOUT),
                    "--output",
                    "/dev/null",
                    url,
                )
            )
            if result.returncode == 0:
                return True

    # If curl is not part of a future live image, fall back to ICMP. When curl
    # is available, require the HTTPS probe so the next Codex download will not
    # immediately fail because DNS or TLS is still broken.
    if not _command_available("curl") and _command_available("ping"):
        for host in ("1.1.1.1", "ping.archlinux.org"):
            result = _run_quiet(
                (
                    "ping",
                    "-c",
                    "1",
                    "-W",
                    str(_NETWORK_CHECK_TIMEOUT),
                    host,
                )
            )
            if result.returncode == 0:
                return True

    return False


def _wifi_devices() -> list[str]:
    """Return wireless interface names exposed by the kernel."""
    try:
        return sorted(
            entry.name
            for entry in Path("/sys/class/net").iterdir()
            if (entry / "wireless").is_dir()
        )
    except OSError:
        return []


def _start_network_services(*, restart: bool = False) -> None:
    action = "restart" if restart else "start"
    if _use_networkmanager():
        # NetworkManager is the live ISO's Wi-Fi path. Stop the other live
        # network managers so they cannot race it for the DHCP lease or route.
        for service in ("iwd.service", "systemd-networkd.service"):
            _run_quiet(("systemctl", "stop", service))
        network_services = ("NetworkManager.service",)
    else:
        network_services = ("iwd.service", "systemd-networkd.service")

    for service in (*network_services, "systemd-resolved.service", "systemd-timesyncd.service"):
        _run_quiet(("systemctl", action, service))
    _run_quiet(("timedatectl", "set-ntp", "true"))


def _set_fallback_dns(devices: Sequence[str]) -> None:
    if not _command_available("resolvectl"):
        return

    for device in devices:
        _run_quiet(("resolvectl", "dns", device, *_FALLBACK_DNS_SERVERS))
        _run_quiet(("resolvectl", "domain", device, "~."))
    _run_quiet(("resolvectl", "flush-caches"))


def _wifi_driver(device: str) -> str:
    try:
        return (Path("/sys/class/net") / device / "device" / "driver").resolve().name
    except OSError:
        return ""


def _disable_rtw89_power_saving(devices: Sequence[str]) -> None:
    """Keep the desktop's RTL8852CE out of its power-saving state.

    In the live session it fails to wake from it ("failed to leave lps
    state"), and each time the connection stalls: DNS lookups time out and the
    install's downloads fail (2026-12-02). Applied even when the network is
    already up, since it is the stalls that break the install, not the
    connection.
    """
    for device in devices:
        if _wifi_driver(device).startswith("rtw89"):
            _run_quiet(("iw", "dev", device, "set", "power_save", "off"))


def _apply_rtw89_live_firmware_fix(devices: Sequence[str]) -> None:
    """Reload RTL8852CE with the stable firmware before connecting.

    The live image contains both rtw8852c firmware variants. The ``-1``
    variant is known to cause bad Wi-Fi/Bluetooth coexistence on the desktop's
    RTL8852CE, and the installed desktop setup already removes it. Apply the
    same fix in the live session, before iwd starts the connection, so the
    installer does not depend on the problematic firmware.
    """
    if not any(_wifi_driver(device) == "rtw89_8852ce" for device in devices):
        return
    if not _RTW89_BAD_FIRMWARE.is_file():
        return

    logger.info("Applying the RTL8852CE live firmware workaround")
    for service in (
        "NetworkManager.service",
        "iwd.service",
        "systemd-networkd.service",
    ):
        _run_quiet(("systemctl", "stop", service))
    try:
        _RTW89_BAD_FIRMWARE.unlink()
    except OSError as error:
        logger.warning("Could not remove the RTL8852CE live firmware variant: %s", error)
        return

    # The firmware is loaded when the PCI driver probes, so removing the file
    # alone is insufficient if the live kernel loaded it during boot.
    for module in ("rtw89_8852ce", "rtw89_8852c", "rtw89_pci", "rtw89_core"):
        _run_quiet(("modprobe", "-r", module))
    result = _run_quiet(("modprobe", "rtw89_8852ce"))
    if result.returncode != 0:
        logger.warning("Could not reload the RTL8852CE driver after the firmware workaround")


def _refresh_wifi(devices: Sequence[str], *, restart_services: bool = False) -> None:
    _start_network_services(restart=restart_services)
    for device in devices:
        if _use_networkmanager():
            connection_name = _networkmanager_connection_name(device)
            _run_quiet(("nmcli", "device", "set", device, "managed", "yes"))
            _run_quiet(("nmcli", "connection", "up", connection_name, "ifname", device))
            _run_quiet(("nmcli", "device", "reapply", device))
        else:
            _run_quiet(("iw", "dev", device, "set", "power_save", "off"))
            _run_quiet(("ip", "link", "set", "dev", device, "up"))
            _run_quiet(("networkctl", "reconfigure", device))
            _run_quiet(("networkctl", "renew", device))


def _wait_for_network(devices: Sequence[str]) -> bool:
    deadline = time.monotonic() + _NETWORK_WAIT_TIMEOUT
    refreshed = False
    fallback_dns_applied = False
    while time.monotonic() < deadline:
        if _network_is_reachable():
            return True

        # Wi-Fi association can precede DHCP. Reconfigure once, then try
        # known-good DNS servers if the router's DNS has not become usable.
        if not refreshed:
            _refresh_wifi(devices)
            refreshed = True
        elif not fallback_dns_applied:
            _set_fallback_dns(devices)
            fallback_dns_applied = True

        time.sleep(1)
    return False


def _networkmanager_connection_name(device: str) -> str:
    return f"{_NETWORKMANAGER_CONNECTION_PREFIX}{device}"


def _connect_wifi_networkmanager(
    devices: Sequence[str], ssid: str, passphrase: str
) -> list[str]:
    connected_devices: list[str] = []
    for device in devices:
        connection_name = _networkmanager_connection_name(device)
        _run_quiet(("nmcli", "connection", "delete", connection_name))
        _run_quiet(("nmcli", "device", "set", device, "managed", "yes"))
        _run_quiet(("nmcli", "device", "wifi", "rescan", "ifname", device))
        result = _run_quiet(
            (
                "nmcli",
                "--wait",
                "30",
                "device",
                "wifi",
                "connect",
                ssid,
                "password",
                passphrase,
                "ifname",
                device,
                "name",
                connection_name,
            )
        )
        if result.returncode != 0:
            continue

        # Bell's reservation is keyed to the hardware Wi-Fi MAC. Ensure the
        # connection uses that MAC when it is reactivated, rather than a
        # privacy-randomized address from a future NetworkManager default.
        _run_quiet(
            (
                "nmcli",
                "connection",
                "modify",
                connection_name,
                "802-11-wireless.mac-address-randomization",
                "never",
            )
        )
        _run_quiet(("nmcli", "connection", "down", connection_name))
        result = _run_quiet(
            ("nmcli", "connection", "up", connection_name, "ifname", device)
        )
        if result.returncode == 0:
            connected_devices.append(device)

    if not connected_devices:
        raise RuntimeError(
            "Could not connect to the requested Wi-Fi network; "
            "check the SSID and password"
        )
    return connected_devices


def _connect_wifi_iwctl(
    devices: Sequence[str], ssid: str, passphrase: str
) -> list[str]:
    connected_devices: list[str] = []
    for device in devices:
        _run_quiet(("ip", "link", "set", "dev", device, "up"))
        _run_quiet(("iwctl", "station", device, "scan"))
        result = _run_quiet(
            (
                "iwctl",
                f"--passphrase={passphrase}",
                "station",
                device,
                "connect",
                ssid,
            )
        )
        if result.returncode == 0:
            connected_devices.append(device)

    if not connected_devices:
        raise RuntimeError(
            "Could not connect to the requested Wi-Fi network; "
            "check the SSID and password"
        )
    return connected_devices


def _connect_wifi(
    devices: Sequence[str], ssid: str, passphrase: str
) -> list[str]:
    if _use_networkmanager():
        return _connect_wifi_networkmanager(devices, ssid, passphrase)
    return _connect_wifi_iwctl(devices, ssid, passphrase)


def _disconnect_wifi(devices: Sequence[str]) -> None:
    for device in devices:
        if _use_networkmanager():
            connection_name = _networkmanager_connection_name(device)
            _run_quiet(("nmcli", "connection", "down", connection_name))
            _run_quiet(("nmcli", "device", "disconnect", device))
            _run_quiet(("nmcli", "connection", "delete", connection_name))
        else:
            _run_quiet(("iwctl", "station", device, "disconnect"))


def _network_failure_hint(devices: Sequence[str]) -> str:
    addresses = [
        _run_quiet(("ip", "-4", "addr", "show", "dev", device)).stdout
        for device in devices
    ]
    if not any("inet " in output for output in addresses):
        return "DHCP did not assign the Wi-Fi interface an IPv4 address"

    routes = [
        _run_quiet(("ip", "route", "show", "default", "dev", device)).stdout
        for device in devices
    ]
    if not any(output.strip() for output in routes):
        return "the Wi-Fi interface has an address but no default route"

    if _command_available("ping"):
        result = _run_quiet(
            (
                "ping",
                "-c",
                "1",
                "-W",
                str(_NETWORK_CHECK_TIMEOUT),
                "1.1.1.1",
            )
        )
        if result.returncode != 0:
            return "the router gave Wi-Fi an address, but external IPv4 traffic is blocked"

    if _command_available("getent"):
        result = _run_quiet(("getent", "hosts", "archlinux.org"))
        if result.returncode != 0:
            return "external traffic works, but DNS resolution is failing"

    return "external traffic and DNS appear available, but HTTPS failed (possibly clock, TLS, or captive portal)"


def connect_live_wifi() -> None:
    """Prompt for Wi-Fi credentials and connect the live installer environment.

    Credentials are passed directly to NetworkManager or iwctl and are never written to the
    repository, ISO, target filesystem, or build log.
    """
    _disable_rtw89_power_saving(_wifi_devices())
    if _network_is_reachable():
        logger.info("Live environment already has working network access")
        return

    if not _use_networkmanager() and not _command_available("iwctl"):
        raise RuntimeError(
            "Neither NetworkManager nor iwctl is available in the live environment"
        )

    devices = _wifi_devices()
    if not devices:
        raise RuntimeError("No wireless interface was found in the live environment")

    ssid = input("Wi-Fi SSID: ").strip()
    if not ssid:
        raise ValueError("Wi-Fi SSID cannot be empty")

    passphrase = getpass.getpass("Wi-Fi password: ")
    if not passphrase:
        raise ValueError("Wi-Fi password cannot be empty")

    _run_quiet(("rfkill", "unblock", "wifi"))
    _apply_rtw89_live_firmware_fix(devices)
    _start_network_services()
    _disable_rtw89_power_saving(devices)  # The driver reload above resets it

    connected_devices: list[str] = []
    for attempt in range(_NETWORK_CONNECT_ATTEMPTS):
        if attempt:
            _disconnect_wifi(connected_devices)
            time.sleep(1)
            _start_network_services(restart=True)

        connected_devices = _connect_wifi(devices, ssid, passphrase)
        _refresh_wifi(connected_devices)
        if _wait_for_network(connected_devices):
            logger.info("Live environment is online")
            return

    hint = _network_failure_hint(connected_devices)
    raise RuntimeError(
        "Wi-Fi associated, but the live environment could not reach the internet "
        f"after automatic recovery attempts ({hint})"
    )

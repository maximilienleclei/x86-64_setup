"""Connect the Arch live environment before a fresh install."""

import getpass
import logging
import shutil
import subprocess
import time
from pathlib import Path
from collections.abc import Sequence

logger = logging.getLogger(__name__)

_NETWORK_CHECK_TIMEOUT = 5
_NETWORK_WAIT_TIMEOUT = 30


def _run_quiet(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a live-environment command without logging its arguments."""
    return subprocess.run(
        list(command),
        check=False,
        capture_output=True,
        text=True,
    )


def _network_is_reachable() -> bool:
    result = _run_quiet(
        (
            "ping",
            "-c",
            "1",
            "-W",
            str(_NETWORK_CHECK_TIMEOUT),
            "ping.archlinux.org",
        )
    )
    return result.returncode == 0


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


def _wait_for_network() -> bool:
    deadline = time.monotonic() + _NETWORK_WAIT_TIMEOUT
    while time.monotonic() < deadline:
        if _network_is_reachable():
            return True
        time.sleep(1)
    return False


def connect_live_wifi() -> None:
    """Prompt for Wi-Fi credentials and connect the live installer environment.

    Credentials are passed directly to iwctl and are never written to the
    repository, ISO, target filesystem, or build log.
    """
    if _network_is_reachable():
        logger.info("Live environment already has working network access")
        return

    if shutil.which("iwctl") is None:
        raise RuntimeError("iwctl is unavailable in the live environment")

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
    _run_quiet(("systemctl", "start", "iwd.service"))

    for device in devices:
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
            break
    else:
        raise RuntimeError(
            "Could not connect to the requested Wi-Fi network; "
            "check the SSID and password"
        )

    if not _wait_for_network():
        raise RuntimeError(
            "Wi-Fi associated, but internet access was not available within 30 seconds"
        )

    logger.info("Live environment is online")

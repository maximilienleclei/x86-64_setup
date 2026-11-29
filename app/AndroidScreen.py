#!/usr/bin/python
"""Show and control an Android device's screen (scrcpy) over its best link.

Usage: x86-64-setup-scrcpy <device>    (a key of DEVICES)

Runs inside the scrcpy sandbox (app/Scrcpy.sh) as
/usr/local/bin/x86-64-setup-android-screen.

The link is chosen in this order:
1. a USB cable;
2. the home network: a connection adb already has, then the addresses the
   devices announce by mDNS (adb's tcpip mode and wireless debugging), then
   every address on the network with adb's port open (the Pixel's address
   changes with the profile in front, and mDNS can still give the old one);
3. the tailnet, by the device's Tailscale name (works away from home);
4. any other connection adb still has.

Devices are recognised by the model adb reports, so no address or serial
number is written here. The adb server is a separate sandboxed service
(config/adb/): it alone holds the key the devices have authorised, in
~/app/adb.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import ipaddress
import json
import os
import socket
import subprocess
import sys


@dataclass(frozen=True)
class Device:
    name: str
    model: str  # As in `adb devices -l` ("model:SM_G960F")
    tailnet_name: str | None = None
    scrcpy_args: tuple[str, ...] = ()


DEVICES = {
    # The TV plays its own sound; the computer only shows it.
    "tv": Device("TV", "BRAVIA_4K_VH22", scrcpy_args=("--no-audio",)),
    "pixel8": Device("Pixel 8", "Pixel_8"),
    "s9": Device("S9", "SM_G960F", tailnet_name="s9"),
    "s10": Device("S10", "SM_G973F", tailnet_name="s10"),
    "tablet": Device("Tablet", "SM_X810", tailnet_name="tablet"),
}
TCPIP_PORT = 5555  # `adb tcpip 5555`
CONNECT_TIMEOUT = 4  # Seconds
PROBE_TIMEOUT = 0.5  # Seconds, per address of the home network
TAILNET_PREFIX = "100."  # Headscale hands out 100.64.0.0/10
TAILNET_STATUS = "X86_64_SETUP_TAILNET_STATUS"


@dataclass(frozen=True)
class Transport:
    serial: str
    state: str
    attributes: dict[str, str]

    @property
    def usb(self) -> bool:
        return "usb" in self.attributes

    @property
    def tailnet(self) -> bool:
        return self.serial.startswith(TAILNET_PREFIX)

    @property
    def host(self) -> str | None:
        """IP address of a network connection made with `adb connect`."""
        if self.usb or ":" not in self.serial:
            return None
        return self.serial.rsplit(":", 1)[0]


def run(*command: str, timeout: float = 10) -> str | None:
    """Output of ``command``, or None if it failed or timed out."""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def transports() -> list[Transport]:
    found = []
    for line in (run("adb", "devices", "-l") or "").splitlines()[1:]:
        fields = line.split()
        if len(fields) < 2:
            continue
        attributes = dict(f.split(":", 1) for f in fields[2:] if ":" in f)
        found.append(Transport(fields[0], fields[1], attributes))
    return found


def mdns_services() -> list[tuple[str, str, str]]:
    """(instance name, service type, address) of each announced device.

    Plain tcpip services come first: they need no pairing.
    """
    services = []
    for line in (run("adb", "mdns", "services") or "").splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1].startswith("_adb"):
            services.append((fields[0], fields[1], fields[2]))
    return sorted(services, key=lambda s: s[1] != "_adb._tcp")


def tailnet_address(name: str) -> str | None:
    """IPv4 address of the online tailnet peer called ``name``.

    The launcher passes `tailscale status --json`: the sandbox cannot ask.
    """
    try:
        status = json.loads(os.environ.get(TAILNET_STATUS, "{}"))
    except json.JSONDecodeError:
        return None
    for peer in (status.get("Peer") or {}).values():
        if peer.get("DNSName", "").split(".")[0] == name and peer.get("Online"):
            ipv4 = [ip for ip in peer.get("TailscaleIPs", []) if "." in ip]
            if ipv4:
                return ipv4[0]
    return None


def responds(serial: str) -> bool:
    """True if the device answers (a stale connection after a move does not)."""
    return run("adb", "-s", serial, "shell", "true", timeout=CONNECT_TIMEOUT) is not None


def matching(device: Device, want) -> str | None:
    """Serial of the first live transport to ``device`` that ``want`` accepts."""
    for transport in transports():
        if (
            transport.state == "device"
            and transport.attributes.get("model") == device.model
            and want(transport)
            and responds(transport.serial)
        ):
            return transport.serial
    return None


def lan(transport: Transport) -> bool:
    return not transport.usb and not transport.tailnet


def connect(address: str) -> None:
    run("adb", "connect", address, timeout=CONNECT_TIMEOUT)


def try_address(device: Device, address: str) -> str | None:
    """Connect to ``address``: its serial if it is ``device``; otherwise the
    connection is closed again."""
    host = address.rsplit(":", 1)[0]
    connect(address)
    serial = matching(device, lambda t: t.host == host)
    if serial is None and any(t.serial == address for t in transports()):
        run("adb", "disconnect", address)
    return serial


def connect_on_lan(device: Device) -> str | None:
    """Connect to the announced addresses until one is ``device``."""
    taken = {t.host for t in transports()} | {t.serial for t in transports()}
    tried = set()
    for instance, service, address in mdns_services():
        host = address.rsplit(":", 1)[0]
        if host in taken or host in tried or f"{instance}.{service}" in taken:
            continue
        tried.add(host)
        serial = try_address(device, address)
        if serial:
            return serial
    return None


def port_open(host: str) -> bool:
    try:
        with socket.create_connection((host, TCPIP_PORT), timeout=PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def home_networks() -> set[ipaddress.IPv4Network]:
    """The /24 networks the devices are on, from the addresses adb knows (a
    VPN on this computer hides its own address on the home network)."""
    hosts = [address.rsplit(":", 1)[0] for _, _, address in mdns_services()]
    hosts += [t.host for t in transports() if t.host]
    networks = set()
    for host in hosts:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            continue
        if address.version == 4 and address.is_private and not host.startswith(TAILNET_PREFIX):
            networks.add(ipaddress.ip_network(f"{host}/24", strict=False))
    return networks


def open_hosts() -> list[str]:
    """The addresses of the home network that have adb's port open."""
    hosts = [str(h) for network in home_networks() for h in network.hosts()]
    with ThreadPoolExecutor(max_workers=64) as pool:
        return [h for h, ok in zip(hosts, pool.map(port_open, hosts)) if ok]


def scan_lan(device: Device) -> str | None:
    """Try every address with adb's port open that adb is not connected to."""
    taken = {t.host for t in transports()}
    for host in open_hosts():
        if host not in taken:
            serial = try_address(device, f"{host}:{TCPIP_PORT}")
            if serial:
                return serial
    return None


def best_serial(device: Device) -> str | None:
    serial = matching(device, lambda t: t.usb) or matching(device, lan)
    serial = serial or connect_on_lan(device) or scan_lan(device)
    if serial is None and device.tailnet_name:
        address = tailnet_address(device.tailnet_name)
        if address:
            connect(f"{address}:{TCPIP_PORT}")
            serial = matching(device, lambda t: t.host == address)
    return serial or matching(device, lambda t: True)


def notify(message: str) -> None:
    run("notify-send", "--app-name=scrcpy", "--icon=scrcpy", "scrcpy", message)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in DEVICES:
        print(f"usage: x86-64-setup-scrcpy {{{','.join(DEVICES)}}}", file=sys.stderr)
        return 2
    device = DEVICES[argv[1]]
    serial = best_serial(device)
    if serial is None:
        notify(
            f"{device.name} not found. Plug it in by USB, or turn on network adb "
            f"on it (`adb tcpip {TCPIP_PORT}` over USB, or wireless debugging), "
            "and accept the authorisation prompt."
        )
        return 1
    print(f"{device.name}: {serial}")
    command = ["scrcpy", "-s", serial, f"--window-title={device.name}", *device.scrcpy_args]
    result = subprocess.run(command, stderr=subprocess.PIPE, text=True, check=False)
    sys.stderr.write(result.stderr)
    # 0: window closed. Otherwise show scrcpy's own explanation.
    if result.returncode != 0:
        errors = [l for l in result.stderr.splitlines() if l.startswith("ERROR")]
        notify(f"{device.name} ({serial}): " + (errors[-1] if errors else "scrcpy stopped"))
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv))

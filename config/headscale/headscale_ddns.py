#!/usr/bin/python
"""Keep Headscale reachable: the router's ports and the DNS record.

Run every 5 minutes by x86-64-setup-headscale-ddns.timer (desktop only).
First it asks the router over UPnP to forward ports 8443 (Headscale), 1765
(Clipboard Sync's hub, x86-64-setup-clipboard-sync), 1766 (Pi Remote's hub,
x86-64-setup-pi-remote), 22000 (Syncthing, for the devices
on Proton VPN) and 8920 (Jellyfin's proxy, x86-64-setup-jellyfin-proxy) to
this machine (the router forgets
them after a restart, and refuses UPnP for port 443). Then it
points headscale.maximilien.leclei.net and jellyfin.maximilien.leclei.net at the home's public IPv4: the
desktop's own traffic leaves through Proton VPN, so the home IP is asked for
through the router's interface, and the record is changed through Porkbun's
API only when it differs. The API key (secrets/porkbun_api.json of the checkout)
is copied to /etc/x86-64-setup/porkbun_api.json at build time.
"""

import ipaddress
import json
import subprocess
import sys
import urllib.request

KEY_FILE = "/etc/x86-64-setup/porkbun_api.json"
DOMAIN = "leclei.net"
# Each name pointed at the home: Headscale and Clipboard Sync, and Jellyfin (behind
# its secret-path proxy)
SUBDOMAINS = ("headscale.maximilien", "jellyfin.maximilien")
TTL = "600"
API = "https://api.porkbun.com/api/json/v3"
VPN_PREFIXES = ("proton", "pvpn", "tailscale", "wg")
PORTS = {"8443": "headscale", "1765": "clipboard_sync", "1766": "pi_remote", "22000": "syncthing", "8920": "jellyfin"}


def router_interface() -> str:
    """The interface of the main table's default route that is not a VPN."""
    routes = json.loads(
        subprocess.run(
            ["ip", "-j", "-4", "route", "show", "default", "table", "main"],
            check=True, capture_output=True, text=True,
        ).stdout
    )
    for route in sorted(routes, key=lambda r: r.get("metric", 0)):
        if route.get("gateway") and not route["dev"].startswith(VPN_PREFIXES):
            return route["dev"]
    raise RuntimeError("no default route through the router")


def local_ip(interface: str) -> str:
    addresses = json.loads(
        subprocess.run(
            ["ip", "-j", "-4", "addr", "show", "dev", interface],
            check=True, capture_output=True, text=True,
        ).stdout
    )
    return addresses[0]["addr_info"][0]["local"]


def forward_ports(interface: str) -> None:
    """Ask the router (UPnP) to forward PORTS to this machine, without expiry."""
    for port, name in PORTS.items():
        subprocess.run(
            ["upnpc", "-m", interface, "-e", name,
             "-a", local_ip(interface), port, port, "TCP"],
            check=True, capture_output=True, text=True, timeout=30,
        )


def home_ip(interface: str) -> str:
    """The public IPv4 seen when leaving through ``interface`` (not the VPN)."""
    for url in ("https://api.ipify.org", "https://ipv4.icanhazip.com"):
        result = subprocess.run(
            ["curl", "-4", "-sSf", "-m", "15", "--interface", interface, url],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            return str(ipaddress.IPv4Address(result.stdout.strip()))
    raise RuntimeError(f"no public IPv4 through {interface}")


def porkbun(path: str, keys: dict, **fields: str) -> dict:
    request = urllib.request.Request(
        f"{API}/{path}",
        data=json.dumps({**keys, **fields}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        answer = json.load(response)
    if answer.get("status") != "SUCCESS":
        raise RuntimeError(f"Porkbun {path}: {answer.get('message', answer)}")
    return answer


def main() -> int:
    with open(KEY_FILE) as file:
        keys = json.load(file)
    interface = router_interface()
    forward_ports(interface)
    ip = home_ip(interface)
    for subdomain in SUBDOMAINS:
        point(subdomain, ip, keys)
        allow_letsencrypt(subdomain, keys)
    return 0


# maximilien.leclei.net points at Codeberg Pages, whose CAA records (allowing only
# Codeberg's own certificate accounts) every name below it inherits: each name
# here gets its own, allowing Let's Encrypt for headscale_cert.sh
CAA = '0 issue "letsencrypt.org"'


def allow_letsencrypt(subdomain: str, keys: dict) -> None:
    """Give subdomain its own CAA record allowing Let's Encrypt, once."""
    records = porkbun(f"dns/retrieveByNameType/{DOMAIN}/CAA/{subdomain}", keys)["records"]
    if any(record["content"].replace('"', "") == CAA.replace('"', "") for record in records):
        return
    porkbun(f"dns/create/{DOMAIN}", keys, name=subdomain, type="CAA", content=CAA, ttl=TTL)
    print(f"{subdomain}.{DOMAIN}: CAA allows Let's Encrypt")


def point(subdomain: str, ip: str, keys: dict) -> None:
    """Make subdomain's A record the home IP, changing it only when it differs."""
    records = porkbun(f"dns/retrieveByNameType/{DOMAIN}/A/{subdomain}", keys)["records"]
    current = [record["content"] for record in records]
    if current == [ip]:
        return
    if records:
        porkbun(f"dns/editByNameType/{DOMAIN}/A/{subdomain}", keys, content=ip, ttl=TTL)
    else:
        porkbun(f"dns/create/{DOMAIN}", keys, name=subdomain, type="A", content=ip, ttl=TTL)
    print(f"{subdomain}.{DOMAIN}: {current or 'none'} -> {ip}")


if __name__ == "__main__":
    sys.exit(main())

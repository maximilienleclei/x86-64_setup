#!/usr/bin/python
"""Point headscale.maximilien.leclei.net at the home's public IPv4.

Run every 5 minutes by x86-64-setup-headscale-ddns.timer (desktop only). The
desktop's own traffic leaves through Proton VPN, so the home IP is asked for
through the router's interface; the record is changed through Porkbun's API
only when it differs. The API key (secrets/porkbun_api.json of the checkout)
is copied to /etc/x86-64-setup/porkbun_api.json at build time.
"""

import ipaddress
import json
import subprocess
import sys
import urllib.request

KEY_FILE = "/etc/x86-64-setup/porkbun_api.json"
DOMAIN = "leclei.net"
SUBDOMAIN = "headscale.maximilien"
TTL = "600"
API = "https://api.porkbun.com/api/json/v3"
VPN_PREFIXES = ("proton", "pvpn", "tailscale", "wg")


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
    ip = home_ip(router_interface())
    records = porkbun(f"dns/retrieveByNameType/{DOMAIN}/A/{SUBDOMAIN}", keys)["records"]
    current = [record["content"] for record in records]
    if current == [ip]:
        return 0
    if records:
        porkbun(f"dns/editByNameType/{DOMAIN}/A/{SUBDOMAIN}", keys, content=ip, ttl=TTL)
    else:
        porkbun(f"dns/create/{DOMAIN}", keys, name=SUBDOMAIN, type="A", content=ip, ttl=TTL)
    print(f"{SUBDOMAIN}.{DOMAIN}: {current or 'none'} -> {ip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

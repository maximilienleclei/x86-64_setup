import importlib
import importlib.util
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from config.hosts import HOSTS
from config.loader import load_config
from util.testing import fake_build

j_configure_system = importlib.import_module("build.j_configure_system")
enable_services = importlib.import_module("build.i_enable_services")
ROOT = Path(__file__).parents[1]


def _ruleset(hostname: str) -> tuple[str, list[str]]:
    with fake_build() as build:
        j_configure_system._install_firewall(hostname, load_config(hostname).llm_direct_link)
        return build.read("/etc/x86-64-setup/firewall.nft"), build.chroot_commands


def _router_ports() -> set[str]:
    spec = importlib.util.spec_from_file_location(
        "headscale_ddns", ROOT / "config/app/Headscale/headscale_ddns.py"
    )
    ddns = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ddns)
    return set(ddns.PORTS)


class FirewallTests(unittest.TestCase):
    def test_every_host_drops_what_it_did_not_ask_for(self) -> None:
        for hostname in HOSTS:
            ruleset, commands = _ruleset(hostname)
            self.assertIn("policy drop", ruleset, hostname)
            self.assertIn('iifname "tailscale0" accept', ruleset, hostname)
            self.assertIn("systemctl enable x86-64-setup-firewall.service", commands, hostname)

    def test_ssh_comes_in_only_through_the_tailnet_and_the_direct_link(self) -> None:
        for hostname in HOSTS:
            ruleset, _ = _ruleset(hostname)
            ports = re.findall(r"dport\s+(\{[^}]*\}|\S+)", ruleset)
            self.assertFalse(any(re.search(r"\b22\b", p) for p in ports), hostname)

    def test_only_the_desktop_opens_the_ports_its_router_forwards(self) -> None:
        router_ports = _router_ports()
        for hostname in HOSTS:
            ruleset, _ = _ruleset(hostname)
            public = re.search(r"chain host_input \{\s*tcp dport \{([^}]*)\} accept", ruleset)
            if hostname == "desktop":
                self.assertIsNotNone(public)
                self.assertEqual({p.strip() for p in public.group(1).split(",")}, router_ports)
            else:
                self.assertIsNone(public, hostname)
                for port in router_ports:
                    self.assertNotIn(port, ruleset, hostname)

    def test_the_desktop_hears_the_routers_upnp_answers(self) -> None:
        # The router answers a search from a port of its own: without these,
        # headscale_ddns.py finds no router (2026-12-19 to 2026-12-20).
        for hostname in HOSTS:
            ruleset, _ = _ruleset(hostname)
            remembers = "udp dport 1900 update @upnp_search { udp sport timeout" in ruleset
            lets_in = re.search(r"chain host_lan_input \{(?:[^{}]|\{[^}]*\})*udp dport @upnp_search accept", ruleset)
            self.assertEqual(remembers, hostname == "desktop", hostname)
            self.assertEqual(lets_in is not None, hostname == "desktop", hostname)

    def test_the_direct_link_is_let_in_on_its_two_ends_only(self) -> None:
        for hostname in HOSTS:
            link = load_config(hostname).llm_direct_link
            ruleset, _ = _ruleset(hostname)
            if link is None:
                self.assertNotIn("direct link's cable", ruleset, hostname)
            else:
                self.assertIn(f'iifname "{link["interface"]}" accept', ruleset, hostname)

    @unittest.skipUnless(shutil.which("nft") and shutil.which("unshare"), "nft or unshare missing")
    def test_ruleset_loads_twice(self) -> None:
        # In a network namespace of its own: the machine's firewall is untouched.
        for hostname in HOSTS:
            ruleset, _ = _ruleset(hostname)
            result = subprocess.run(
                ["unshare", "-rn", "sh", "-c", 'printf %s "$1" | nft -f - && printf %s "$1" | nft -f -', "sh", ruleset],
                capture_output=True, text=True,
            )
            if "Operation not permitted" in result.stderr and "unshare" in result.stderr:
                self.skipTest("no user namespaces")
            self.assertEqual(result.returncode, 0, f"{hostname}: {result.stderr}")

    def test_llmnr_is_off(self) -> None:
        with fake_build() as build:
            j_configure_system._disable_llmnr()
            self.assertEqual(
                build.read("/etc/systemd/resolved.conf.d/10-x86-64-setup-no-llmnr.conf"),
                "[Resolve]\nLLMNR=no\n",
            )

    def test_ssh_takes_keys_only(self) -> None:
        for hostname in HOSTS:
            with fake_build() as build:
                enable_services.i_enable_services("max", hostname)
                config = build.read("/etc/ssh/sshd_config.d/12-x86-64-setup-keys-only.conf")
            self.assertIn("PasswordAuthentication no\n", config)
            self.assertIn("KbdInteractiveAuthentication no\n", config)


if __name__ == "__main__":
    unittest.main()

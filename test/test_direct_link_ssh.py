import importlib
import unittest
from pathlib import Path

from config.hosts import HOSTS
from config.loader import load_config

enable_services = importlib.import_module("build.i_enable_services")


class DirectLinkSshTests(unittest.TestCase):
    def test_each_end_of_the_cable_reaches_the_other_over_it_while_it_is_up(self) -> None:
        ends = [host for host in HOSTS if load_config(host).llm_direct_link]
        self.assertEqual(len(ends), 2)
        for host in ends:
            other = next(h for h in ends if h != host)
            mine = load_config(host).llm_direct_link["address"].split("/")[0]
            theirs = load_config(other).llm_direct_link["address"].split("/")[0]
            text = enable_services.direct_link_ssh(host)
            self.assertIn(f'Match originalhost {other} exec "ip -4 -o address show to {mine} | grep -q ."', text)
            self.assertIn(f"  HostName {theirs}\n", text)
            self.assertIn(f"  HostKeyAlias {other}\n", text)
            self.assertTrue(text.splitlines()[-1].strip().startswith("Ciphers aes128-gcm@openssh.com"))

    def test_a_machine_without_the_cable_gets_nothing(self) -> None:
        for host in HOSTS:
            if not load_config(host).llm_direct_link:
                self.assertIsNone(enable_services.direct_link_ssh(host))

    def test_the_users_ssh_config_includes_it_before_any_host(self) -> None:
        text = (Path(__file__).parents[1] / "config/home/.ssh/config").read_text()
        self.assertLess(text.index("Include config.d/*"), text.index("Host "))


if __name__ == "__main__":
    unittest.main()

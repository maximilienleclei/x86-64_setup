import importlib.util
import json
import unittest
from pathlib import Path


class ProtonVPNTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    settings_path = (
        project_root
        / "config/home/app/Proton VPN/.config/Proton/VPN/settings.json"
    )

    def test_default_settings_enable_permanent_kill_switch_without_split_tunneling(self) -> None:
        settings = json.loads(self.settings_path.read_text())
        split_tunneling = settings["features"]["split_tunneling"]
        excluded_apps = split_tunneling["config_by_mode"]["exclude"]["app_paths"]

        self.assertEqual(settings["killswitch"], 2)  # Permanent: nothing leaves outside the VPN
        self.assertFalse(split_tunneling["enabled"])
        self.assertEqual(excluded_apps, [])

    def test_sandbox_shows_the_public_suffix_list_that_python_fido2_links_to(self) -> None:
        launcher = (self.project_root / "config/app/Proton VPN/Proton VPN.sh").read_text()
        self.assertIn("--ro-bind-try /usr/share/publicsuffix /usr/share/publicsuffix", launcher)
        self.assertIn('"${public_suffix_binds[@]}"', launcher)


_spec = importlib.util.spec_from_file_location("vpn_watchdog", Path(__file__).parents[1] / "config/app/Proton VPN/vpn_watchdog.py")
watchdog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watchdog)


class VPNWatchdogTests(unittest.TestCase):
    def test_reads_the_apps_state(self) -> None:
        line = "2026-12-09T20:21:26 | proton.vpn.core.vpnconnector:495 | INFO | CONN:STATE_CHANGED | Connecting"
        self.assertEqual(watchdog.parse(line, 100.0), ("Connecting", 100.0))
        self.assertEqual(watchdog.parse("... CONN:STATE_CHANGED | Disconnected (initial state)", 5.0), ("Disconnected", 5.0))
        self.assertIsNone(watchdog.parse("APP:PROCESS_START", 5.0))

    def test_an_error_waited_on_too_long_is_a_hang(self) -> None:
        # Its reconnector waits 2 ** tries seconds: 2 hours at the 13th
        self.assertTrue(watchdog.hung(("Error", 0.0), watchdog.ERROR_SECONDS))
        self.assertFalse(watchdog.hung(("Error", 0.0), watchdog.ERROR_SECONDS - 1))

    def test_only_a_connection_stuck_connecting_is_a_hang(self) -> None:
        self.assertTrue(watchdog.hung(("Connecting", 0.0), watchdog.HANG_SECONDS))
        self.assertFalse(watchdog.hung(("Connecting", 0.0), watchdog.HANG_SECONDS - 1))
        self.assertFalse(watchdog.hung(("Disconnected", 0.0), 10_000))  # Disconnected by hand: left alone
        self.assertFalse(watchdog.hung(("Connected", 0.0), 10_000))
        self.assertFalse(watchdog.hung(None, 10_000))


if __name__ == "__main__":
    unittest.main()

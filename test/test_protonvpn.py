import importlib.util
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch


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

    def test_reads_the_state_of_a_journal_entry(self) -> None:
        entry = {"MESSAGE": "... | INFO | CONN:STATE_CHANGED | Error", "__REALTIME_TIMESTAMP": "2500000", "__CURSOR": "s=1"}
        self.assertEqual(watchdog.entry_state(json.dumps(entry).encode()), ("Error", 2.5, "s=1"))
        self.assertIsNone(watchdog.entry_state(json.dumps({**entry, "MESSAGE": [67, 79]}).encode()))  # Not text
        self.assertIsNone(watchdog.entry_state(b"not json"))

    def test_an_error_waited_on_too_long_is_a_hang(self) -> None:
        # Its reconnector waits 2 ** tries seconds: 2 hours at the 13th
        self.assertEqual(watchdog.restart_due(("Error", 1000.0), 0.0), 1000.0 + watchdog.ERROR_SECONDS)

    def test_only_a_connection_stuck_connecting_is_a_hang(self) -> None:
        self.assertEqual(watchdog.restart_due(("Connecting", 1000.0), 0.0), 1000.0 + watchdog.HANG_SECONDS)
        self.assertIsNone(watchdog.restart_due(("Disconnected", 0.0), 0.0))  # Disconnected by hand: left alone
        self.assertIsNone(watchdog.restart_due(("Connected", 0.0), 0.0))
        self.assertIsNone(watchdog.restart_due(None, 0.0))

    def test_restarts_at_most_once_per_cooldown(self) -> None:
        self.assertEqual(watchdog.restart_due(("Connecting", 0.0), 1000.0), 1000.0 + watchdog.COOLDOWN_SECONDS)

    def follow(self, last: tuple[str, float, str], journal: list[str], seconds: float) -> tuple[int, list]:
        """main() with the app's last state, then journalctl printing these lines and stopping after seconds."""
        script = "import sys, time\nfor line in sys.argv[2:]: print(line, flush=True)\ntime.sleep(float(sys.argv[1]))\n"
        restarts = []
        with (
            patch.object(watchdog, "last_state", lambda: last),
            patch.object(watchdog, "JOURNAL", [sys.executable, "-c", script, str(seconds), *journal]),
            patch.object(watchdog.subprocess, "run", lambda command, **_: restarts.append(command)),
            patch.object(watchdog, "log", lambda message: None),
        ):
            return watchdog.main(), restarts

    def test_a_hang_under_way_at_start_is_restarted_once(self) -> None:
        status, restarts = self.follow(("Connecting", time.time() - 1000, "s=1"), [], 0.3)
        self.assertEqual(restarts, [["systemctl", "--user", "restart", watchdog.APP_UNIT]])
        self.assertEqual(status, 1)  # journalctl stopped: systemd starts the watchdog again

    def test_a_later_state_cancels_the_deadline(self) -> None:
        now = time.time()
        connected = {"MESSAGE": "CONN:STATE_CHANGED | Connected", "__REALTIME_TIMESTAMP": str(int(now * 1e6)),
                     "__CURSOR": "s=2"}
        due_soon = now - watchdog.HANG_SECONDS + 0.5
        _, restarts = self.follow(("Connecting", due_soon, "s=1"), [json.dumps(connected)], 1.0)
        self.assertEqual(restarts, [])  # Without the line, its deadline came before journalctl stopped


if __name__ == "__main__":
    unittest.main()

"""The direct cable kept at full speed (config/system/llm_direct_link/link_speed.py)."""

import importlib
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

_SCRIPT = Path(__file__).resolve().parents[1] / "config/system/llm_direct_link/link_speed.py"
_spec = importlib.util.spec_from_file_location("link_speed", _SCRIPT)
link_speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(link_speed)

j_configure_system = importlib.import_module("build.j_configure_system")


class SpeedOfTests(unittest.TestCase):
    def test_the_speed_the_cables_port_came_up_at(self) -> None:
        line = "r8169 0000:06:00.0 enp6s0: Link is Up - 100Mbps/Full - flow control off"
        self.assertEqual(link_speed.speed_of(line, "enp6s0"), 100)
        self.assertEqual(link_speed.speed_of("r8169 x enp6s0: Link is Up - 2.5Gbps/Full - flow control rx/tx", "enp6s0"), 2500)

    def test_another_port_or_line_is_none(self) -> None:
        self.assertIsNone(link_speed.speed_of("r8169 x enp16s0: Link is Up - 100Mbps/Full", "enp6s0"))
        self.assertIsNone(link_speed.speed_of("r8169 x enp6s0: Link is Down", "enp6s0"))


class WatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        patches = [mock.patch.object(link_speed, "reset"), mock.patch.object(link_speed.time, "sleep"),
                   mock.patch.object(link_speed, "current_mbps"), mock.patch.object(link_speed, "log"),
                   mock.patch.object(link_speed, "notify")]
        self.reset, _, self.now, _, self.notify = (p.start() for p in patches)
        for p in patches:
            self.addCleanup(p.stop)
        self.watcher = link_speed.Watcher("enp6s0")

    def test_a_slow_link_is_taken_down_and_up_again(self) -> None:
        self.now.return_value = 100
        self.assertTrue(self.watcher.came_up(100))
        self.reset.assert_called_once_with("enp6s0")

    def test_a_full_speed_link_is_left_alone(self) -> None:
        self.assertFalse(self.watcher.came_up(2500))
        self.reset.assert_not_called()

    def test_a_link_at_full_speed_a_moment_later_is_left_alone(self) -> None:
        # The other machine's reset, seen here too, had it agree on full speed meanwhile
        self.now.return_value = 2500
        self.assertFalse(self.watcher.came_up(100))
        self.reset.assert_not_called()

    def test_a_link_that_stays_slow_is_tried_three_times_until_it_comes_up_at_full_speed(self) -> None:
        self.now.return_value = 100
        self.assertEqual([self.watcher.came_up(100) for _ in range(5)], [True, True, True, False, False])
        self.assertEqual(self.reset.call_count, link_speed.TRIES)
        self.notify.assert_called_once_with("enp6s0", 100)  # Told once, not at each slow link after
        self.watcher.came_up(2500)
        self.assertTrue(self.watcher.came_up(100))

    def test_a_link_back_at_full_speed_is_told_of_again_when_it_stays_slow_once_more(self) -> None:
        self.now.return_value = 100
        for _ in range(link_speed.TRIES + 1):
            self.watcher.came_up(100)
        self.watcher.came_up(2500)
        for _ in range(link_speed.TRIES + 1):
            self.watcher.came_up(100)
        self.assertEqual(self.notify.call_count, 2)


class NotifyTests(unittest.TestCase):
    def test_the_user_is_told_in_their_session(self) -> None:
        with mock.patch.object(link_speed.subprocess, "run") as run:
            link_speed.notify("enp6s0", 100)
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["systemd-run", f"--machine={link_speed.USER}@.host", "--user", "--quiet"])
        self.assertIn("notify-send", command)
        self.assertIn("Direct cable stuck at 100 Mb/s", command)


class InstallTests(unittest.TestCase):
    def test_a_host_with_the_cable_keeps_it_at_full_speed(self) -> None:
        from util.testing import fake_build

        with fake_build() as build:
            j_configure_system._install_llm_direct_link("legion", {"interface": "enp6s0", "address": "10.42.0.2/24"})
            command = build.path("/usr/local/bin/x86-64-setup-direct-link-speed")
            self.assertTrue(command.stat().st_mode & 0o111)
            unit = build.read("/etc/systemd/system/x86-64-setup-direct-link-speed@.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-direct-link-speed %i", unit)
            self.assertIn("systemctl enable x86-64-setup-direct-link-speed@enp6s0.service", build.chroot_commands)

    def test_a_host_without_it_gets_nothing(self) -> None:
        from util.testing import fake_build

        with fake_build() as build:
            j_configure_system._install_llm_direct_link("macbook", None)
            self.assertFalse(build.path("/usr/local/bin/x86-64-setup-direct-link-speed").exists())
            self.assertEqual(build.chroot_commands, [])


if __name__ == "__main__":
    unittest.main()

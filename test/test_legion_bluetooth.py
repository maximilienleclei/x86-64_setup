"""legion's Bluetooth chip is made to listen again after sleep when the kernel lost track of it."""
import importlib
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

desktop_io = importlib.import_module("build.lb_configure_desktop_io")

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bt_resync", ROOT / "config/host/legion/bluetooth-scan-resync.py")
resync = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(resync)

UNIT = "legion-bluetooth-scan-resync.service"


class InstallTests(unittest.TestCase):
    def test_it_runs_after_every_kind_of_sleep(self) -> None:
        with fake_build() as build:
            desktop_io.setup_bt_scan_resync()
            unit = build.path(f"/etc/systemd/system/{UNIT}").read_text()
            self.assertTrue(build.path("/usr/local/libexec/legion-bluetooth-scan-resync").exists())
            for target in desktop_io.SLEEP_TARGETS:
                link = build.path(f"/etc/systemd/system/{target}.wants/{UNIT}")
                self.assertEqual(str(link.readlink()), f"../{UNIT}")
        wanted_by = next(line for line in unit.splitlines() if line.startswith("WantedBy="))
        self.assertEqual(wanted_by.removeprefix("WantedBy=").split(), list(desktop_io.SLEEP_TARGETS))
        self.assertIn("ConditionHost=legion", unit)


class ResyncTests(unittest.TestCase):
    def run_with(self, kernel, chip):
        """Run the check with the kernel's belief and the chip's answers given; return the power calls."""
        calls = []
        with mock.patch.object(resync, "kernel_page_scan", side_effect=kernel), \
                mock.patch.object(resync, "chip_page_scan", side_effect=chip), \
                mock.patch.object(resync, "power", side_effect=calls.append), \
                mock.patch.object(resync.time, "sleep"), \
                mock.patch("builtins.print"):
            resync.main()
        return calls

    def test_agreeing_leaves_the_adapter_alone(self) -> None:
        self.assertEqual(self.run_with([True], [True]), [])
        self.assertEqual(self.run_with([False], [False]), [])

    def test_a_chip_that_stopped_listening_restarts_the_adapter(self) -> None:
        self.assertEqual(self.run_with([True, True, True], [False, False, True]), [False, True])

    def test_a_mismatch_that_settles_on_the_recheck_is_left_alone(self) -> None:
        self.assertEqual(self.run_with([True, True], [False, True]), [])

    def test_bluetooth_off_is_left_off(self) -> None:
        self.assertEqual(self.run_with([None], []), [])


if __name__ == "__main__":
    unittest.main()

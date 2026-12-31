"""config/host/deck/steam_button.py: the Deck's Steam button opens the Digital Play Interface, on the Deck only."""

import importlib.util
import unittest
import unittest.mock
from pathlib import Path

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("steam_button", ROOT / "config/host/deck/steam_button.py")
steam_button = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(steam_button)


def event(action: str, devpath: str) -> list[str]:
    """One event as udevadm monitor --property prints it."""
    return [f"UDEV  [12.3] {action}      {devpath} (hidraw)\n", f"ACTION={action}\n", f"DEVPATH={devpath}\n",
            "SUBSYSTEM=hidraw\n", "DEVNAME=/dev/hidraw3\n", "\n"]


DECK = "/devices/pci0000:00/0000:00:08.1/0000:04:00.4/usb3/3-3/3-3:1.2/0003:28DE:1205.0005/hidraw/hidraw3"
KEYBOARD = "/devices/pci0000:00/0000:00:08.1/0000:04:00.3/usb1/1-1/1-1.3/1-1.3:1.0/0003:04D9:A088.0004/hidraw/hidraw2"


def report(byte9: int = 0, kind: int = 0x09) -> bytes:
    data = bytearray(64)
    data[0], data[2], data[3], data[9] = 0x01, kind, 0x40, byte9
    return bytes(data)


class SteamButtonTests(unittest.TestCase):
    def test_the_steam_button_is_read_from_the_state_report(self) -> None:
        self.assertTrue(steam_button.steam_pressed(report(0x20)))
        self.assertFalse(steam_button.steam_pressed(report(0x00)))
        self.assertFalse(steam_button.steam_pressed(report(0x10 | 0x40)))  # View and Options
        self.assertFalse(steam_button.steam_pressed(report(0x20, kind=0x04)))  # Not a state report

    def test_view_and_menu_together_close_the_window(self) -> None:
        self.assertTrue(steam_button.close_pressed(report(0x10 | 0x40)))
        self.assertTrue(steam_button.close_pressed(report(0x10 | 0x40 | 0x20)))
        self.assertFalse(steam_button.close_pressed(report(0x10)))
        self.assertFalse(steam_button.close_pressed(report(0x40)))
        self.assertFalse(steam_button.close_pressed(report(0x10 | 0x40, kind=0x04)))
        self.assertEqual(steam_button.CLOSE_WINDOW, ["/usr/local/bin/x86-64-setup-controller-close", "close"])

    def test_the_steam_button_opens_the_interface_as_every_controllers_home(self) -> None:
        # controller_close.py starts it, or brings it to the front (test_controller_close.py)
        self.assertEqual(steam_button.OPEN_INTERFACE, ["/usr/local/bin/x86-64-setup-controller-close", "open"])

    def test_it_waits_for_udev_to_add_the_controller(self) -> None:
        lines = iter(event("add", KEYBOARD) + event("remove", DECK) + event("add", DECK) + event("add", DECK))
        steam_button.wait_for_controller(lines)
        self.assertEqual(next(lines), event("add", DECK)[0])  # Returned at the end of the first add of the Deck's
        with self.assertRaises(RuntimeError):  # udevadm ended: the service restarts it
            steam_button.wait_for_controller(iter(event("add", KEYBOARD)))
        self.assertEqual(steam_button.UDEV_MONITOR[:3], ["udevadm", "monitor", "--udev"])

    def test_it_listens_to_udev_before_it_looks_and_looks_again_at_each_add(self) -> None:
        calls = []
        monitor = unittest.mock.Mock(stdout=["lines"])
        opens = iter([None, None, 7])

        def opened():
            calls.append("open")
            return next(opens)

        with unittest.mock.patch.object(steam_button, "listening_monitor", lambda: calls.append("listen") or monitor), \
                unittest.mock.patch.object(steam_button, "open_controller", opened), \
                unittest.mock.patch.object(steam_button, "wait_for_controller", lambda lines: calls.append("wait")), \
                unittest.mock.patch("builtins.print"):
            self.assertEqual(steam_button.find_controller(), 7)
        self.assertEqual(calls, ["listen", "open", "wait", "open", "wait", "open"])
        monitor.kill.assert_called_once()  # Not left running while the controller is read

    def test_the_monitor_listens_once_it_says_so(self) -> None:
        process = unittest.mock.Mock(stdout=iter(["monitor will print the received events for:\n",
                                                  "UDEV - the event which udev sends out after rule processing\n",
                                                  "\n"]))
        with unittest.mock.patch.object(steam_button.subprocess, "Popen", return_value=process):
            self.assertIs(steam_button.listening_monitor(), process)
        self.assertEqual(next(process.stdout), "\n")
        process.stdout = iter(["monitor will print the received events for:\n"])
        with unittest.mock.patch.object(steam_button.subprocess, "Popen", return_value=process), \
                self.assertRaises(RuntimeError):
            steam_button.listening_monitor()

    def test_nothing_sleeps_or_retries_on_a_timer(self) -> None:
        source = (ROOT / "config/host/deck/steam_button.py").read_text()
        self.assertNotIn("sleep(", source)
        self.assertFalse(hasattr(steam_button, "RETRY_SECONDS"))

    def test_only_the_deck_runs_it_with_its_session(self) -> None:
        import build.lg_watch_deck_steam_button as step
        with fake_build() as build:
            step.setup_steam_button()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-steam-button").is_file())
            link = build.path("/etc/systemd/user/plasma-workspace.target.wants/x86-64-setup-steam-button.service")
            self.assertEqual(str(link.readlink()), "/etc/systemd/user/x86-64-setup-steam-button.service")
        hardware = (ROOT / "build/l_configure_hardware.py").read_text()
        deck = hardware[hardware.index('if hostname == "deck":'):hardware.index('if hostname in ("legion", "deck"):')]
        self.assertIn("deck_steam_button.setup_steam_button()", deck)
        self.assertEqual(hardware.count("setup_steam_button()"), 1)


if __name__ == "__main__":
    unittest.main()

"""config/host/deck/steam_button.py: the Deck's Steam button opens the Digital Play Interface, on the Deck only."""

import importlib.util
import unittest
from pathlib import Path

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("steam_button", ROOT / "config/host/deck/steam_button.py")
steam_button = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(steam_button)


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

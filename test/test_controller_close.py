"""config/service/controller_close/controller_close.py: Start + Select on any controller closes the
window in front, Home opens the Digital Play Interface or brings it to the front, on every PC."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("controller_close", ROOT / "config/service/controller_close/controller_close.py")
controller_close = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(controller_close)

EV_KEY, EV_ABS = 0x01, 0x03
START, SELECT, HOME, SOUTH = controller_close.BTN_START, controller_close.BTN_SELECT, controller_close.BTN_MODE, 0x130


class ControllerCloseTests(unittest.TestCase):
    def test_start_and_select_in_either_order(self) -> None:
        combo = controller_close.Buttons()
        self.assertIsNone(combo.press(EV_KEY, SELECT, 1))
        self.assertEqual(combo.press(EV_KEY, START, 1), "close")
        combo = controller_close.Buttons()
        self.assertIsNone(combo.press(EV_KEY, START, 1))
        self.assertEqual(combo.press(EV_KEY, SELECT, 1), "close")

    def test_a_release_another_button_or_a_key_repeat_doesnt_count(self) -> None:
        combo = controller_close.Buttons()
        combo.press(EV_KEY, START, 1)
        combo.press(EV_KEY, START, 0)
        self.assertIsNone(combo.press(EV_KEY, SELECT, 1))
        self.assertIsNone(combo.press(EV_KEY, SOUTH, 1))
        self.assertIsNone(combo.press(EV_ABS, START, 1))
        combo.press(EV_KEY, START, 1)
        self.assertIsNone(combo.press(EV_KEY, START, 2))  # Held: closed once, on the press

    def test_home_opens_the_interface_once_per_press(self) -> None:
        controller = controller_close.Buttons()
        self.assertEqual(controller.press(EV_KEY, HOME, 1), "open")
        self.assertIsNone(controller.press(EV_KEY, HOME, 2))  # Held
        self.assertIsNone(controller.press(EV_KEY, HOME, 0))
        self.assertIsNone(controller.press(EV_ABS, HOME, 1))
        controller = controller_close.Buttons(home_code=0x13D)  # Where SDL's mapping says
        self.assertIsNone(controller.press(EV_KEY, HOME, 1))
        self.assertEqual(controller.press(EV_KEY, 0x13D, 1), "open")

    def test_each_controller_has_its_own_start_and_select(self) -> None:
        combo = controller_close.Buttons(select_code=0x138, start_code=0x139)  # A HORIPAD's − and +
        self.assertIsNone(combo.press(EV_KEY, SELECT, 1))
        self.assertIsNone(combo.press(EV_KEY, START, 1))
        self.assertIsNone(combo.press(EV_KEY, 0x138, 1))
        self.assertEqual(combo.press(EV_KEY, 0x139, 1), "close")

    def test_buttons_in_sdls_order(self) -> None:
        # The joystick's buttons first (BTN_JOYSTICK, 0x120, and up), then those below: a key 0x2 and
        # 0x130-0x13d (a HORIPAD's 14 buttons), the highest word first as sysfs writes it
        self.assertEqual(controller_close.buttons("3fff000000000000 0 0 0 4"), [*range(0x130, 0x13E), 0x2])

    def test_start_select_and_home_from_sdls_mapping(self) -> None:
        horipad = list(range(0x130, 0x13E))
        mapping = "030000000d0f0000c100000011010000,Horipad,a:b1,b:b2,back:b8,guide:b12,start:b9,leftx:a0,platform:Linux,"
        self.assertEqual(controller_close.button_codes(mapping, horipad), (0x138, 0x139, 0x13C))
        # No mapping, or one that names none as a button: evdev's own Select, Start and Mode
        self.assertEqual(controller_close.button_codes(None, horipad), (SELECT, START, HOME))
        self.assertEqual(
            controller_close.button_codes("0300,Pad,back:+a2,start:b40,guide:h0.1,", horipad), (SELECT, START, HOME)
        )
        self.assertEqual(controller_close.button_codes("0300,Pad,feedback:b1,a:b0,", horipad), (SELECT, START, HOME))

    def test_joysticks_but_the_decks_own_controller(self) -> None:
        with tempfile.TemporaryDirectory() as sysfs:
            def device(event: str, vendor: str, product: str, joystick: bool = True) -> None:
                folder = Path(sysfs, event, "device")
                (folder / "id").mkdir(parents=True)
                (folder / "id/vendor").write_text(f"{vendor}\n")
                (folder / "id/product").write_text(f"{product}\n")
                if joystick:
                    (folder / "js0").mkdir()
            device("event3", "057e", "2009")  # A Switch Pro controller
            device("event4", "046d", "c52b", joystick=False)  # A mouse
            device("event5", "28de", "1205")  # The Deck's controls
            self.assertEqual(controller_close.joysticks(Path(sysfs)), ["/dev/input/event3"])

    def test_the_kwin_script_spares_the_interface(self) -> None:
        script = (ROOT / "config/service/controller_close/close_window.js").read_text()
        self.assertIn('"Digital Play Interface"', script)
        self.assertIn("normalWindow", script)  # Not the desktop or a panel
        self.assertIn("transientFor", script)  # Nor the interface's dialogs

    def test_the_kwin_script_brings_the_interface_to_the_front_fullscreen(self) -> None:
        script = (ROOT / "config/service/controller_close/raise_interface.js").read_text()
        self.assertIn('"Digital Play Interface"', script)
        self.assertIn("minimized = false", script)
        self.assertIn("fullScreen = true", script)
        self.assertIn("workspace.activeWindow = window", script)

    def test_the_interface_is_recognized_by_its_launcher_or_its_python(self) -> None:
        interface = controller_close.INTERFACE
        self.assertTrue(controller_close.is_interface(["/usr/bin/bash", f"{interface}/run.sh"]))
        self.assertTrue(
            controller_close.is_interface(["/home/max/app/Digital Play Interface/venv/bin/python", "main.py"])
        )
        self.assertFalse(controller_close.is_interface(["/usr/bin/python", "main.py"]))
        self.assertFalse(controller_close.is_interface(["/usr/local/bin/x86-64-setup-controller-close"]))
        self.assertFalse(controller_close.is_interface([]))

    def test_running_processes_are_looked_up_in_proc(self) -> None:
        with tempfile.TemporaryDirectory() as proc:
            (Path(proc) / "12").mkdir()
            (Path(proc) / "12/cmdline").write_bytes(b"/usr/bin/kate\0notes.txt\0")
            self.assertFalse(controller_close.interface_running(Path(proc)))
            (Path(proc) / "34").mkdir()
            (Path(proc) / "34/cmdline").write_bytes(b"/home/max/app/Digital Play Interface/venv/bin/python\0main.py\0")
            self.assertTrue(controller_close.interface_running(Path(proc)))

    def test_the_launch_is_the_menu_entrys_fullscreen(self) -> None:
        entry = (ROOT / "config/home/.local/share/applications/DigitalPlayInterface.desktop").read_text()
        exec_line = next(line for line in entry.splitlines() if line.startswith("Exec="))
        self.assertEqual(exec_line, f'Exec={controller_close.LAUNCH[0]} "{controller_close.LAUNCH[1]}"')
        self.assertEqual(controller_close.LAUNCH[2:], ["--fullscreen"])

    def test_every_pc_runs_it_with_its_session(self) -> None:
        import build.nb_setup_app_services as services
        with fake_build() as build:
            services.setup_controller_close()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-controller-close").is_file())
            self.assertTrue(build.path(controller_close.CLOSE_SCRIPT).is_file())
            self.assertTrue(build.path(controller_close.RAISE_SCRIPT).is_file())
            unit = "x86-64-setup-controller-close.service"
            self.assertTrue(build.path(f"/etc/systemd/user/plasma-workspace.target.wants/{unit}").is_symlink())
        apps = (ROOT / "build/n_setup_apps.py").read_text()
        call = apps.index("services.setup_controller_close()")
        self.assertLess(call, apps.index('if hostname == "desktop":'))  # Not behind a host check


if __name__ == "__main__":
    unittest.main()

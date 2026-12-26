"""config/system/controllers/joycon_pairs.py: a left and a right Joy-Con one controller, paired as SDL pairs them."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("joycon_pairs", ROOT / "config/system/controllers/joycon_pairs.py")
joycon_pairs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(joycon_pairs)
LEFT, RIGHT = joycon_pairs.LEFT, joycon_pairs.RIGHT


class PairsTests(unittest.TestCase):
    def test_the_first_free_left_pairs_with_the_first_free_right_in_the_order_they_connect(self) -> None:
        pairs = joycon_pairs.Pairs()
        self.assertEqual(pairs.connect("event20", LEFT), [])
        self.assertEqual(pairs.connect("event21", LEFT), [])  # Two lefts: no pair
        self.assertEqual(pairs.connect("event22", RIGHT), [("event20", "event22")])
        self.assertEqual(pairs.connect("event23", RIGHT), [("event21", "event23")])
        self.assertEqual(pairs.connect("event23", RIGHT), [])  # Said again: nothing new

    def test_one_gone_its_partner_pairs_with_the_next_one_free(self) -> None:
        pairs = joycon_pairs.Pairs()
        for event, side in (("event20", LEFT), ("event22", RIGHT), ("event24", RIGHT)):
            pairs.connect(event, side)
        self.assertEqual(pairs.disconnect("event20"), (("event20", "event22"), []))  # Two rights left: no pair
        self.assertEqual(pairs.connect("event25", LEFT), [("event25", "event22")])  # The right that came first
        self.assertEqual(pairs.disconnect("event22"), (("event25", "event22"), [("event25", "event24")]))
        self.assertEqual(pairs.disconnect("event99"), (None, []))
        self.assertEqual(pairs.pairs, [("event25", "event24")])

    def test_the_rail_buttons_are_extra_buttons_and_the_rest_passes_as_it_is(self) -> None:
        key, axis, syn = joycon_pairs.EV_KEY, joycon_pairs.EV_ABS, joycon_pairs.EV_SYN
        happy = joycon_pairs.BTN_TRIGGER_HAPPY
        self.assertEqual(joycon_pairs.translate(LEFT, key, joycon_pairs.BTN_TR), happy[0])  # Left's SR
        self.assertEqual(joycon_pairs.translate(RIGHT, key, joycon_pairs.BTN_TL2), happy[3])  # Right's SL
        self.assertEqual(joycon_pairs.translate(LEFT, key, joycon_pairs.BTN_TL), joycon_pairs.BTN_TL)  # L
        self.assertEqual(joycon_pairs.translate(RIGHT, key, joycon_pairs.BTN_TR), joycon_pairs.BTN_TR)  # R
        self.assertEqual(joycon_pairs.translate(RIGHT, axis, joycon_pairs.ABS_RX), joycon_pairs.ABS_RX)
        self.assertIsNone(joycon_pairs.translate(LEFT, axis, 0x10))  # Not a stick
        self.assertEqual(joycon_pairs.translate(LEFT, syn, 0), 0)
        self.assertIsNone(joycon_pairs.translate(LEFT, 0x04, 0))  # EV_MSC

    def test_a_joy_cons_buttons_are_told_from_its_motion_sensors_and_other_devices(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            for event, product, name in (("event5", "2006", "Joy-Con (L)"), ("event6", "2006", "Joy-Con (L) (IMU)"),
                                         ("event7", "2007", "Joy-Con (R)"), ("event8", "2008", joycon_pairs.NAME),
                                         ("event9", "2009", "Pro Controller")):
                device = Path(root) / event / "device"
                (device / "id").mkdir(parents=True)
                (device / "id/vendor").write_text("057e\n")
                (device / "id/product").write_text(product + "\n")
                (device / "name").write_text(name + "\n")
            found = {e: joycon_pairs.side(e, Path(root)) for e in ("event5", "event6", "event7", "event8", "event9")}
            self.assertEqual(found, {"event5": LEFT, "event6": None, "event7": RIGHT, "event8": None, "event9": None})
            self.assertIsNone(joycon_pairs.side("event1", Path(root)))  # Gone

    def test_only_an_input_event_devices_uevent_counts(self) -> None:
        add = b"add@/devices/x/input/input46/event22\0ACTION=add\0SUBSYSTEM=input\0DEVNAME=input/event22\0"
        self.assertEqual(joycon_pairs.parse_uevent(add), ("add", "event22"))
        js = b"add@/devices/x/input/input46/js1\0ACTION=add\0SUBSYSTEM=input\0DEVNAME=input/js1\0"
        self.assertIsNone(joycon_pairs.parse_uevent(js))
        self.assertIsNone(joycon_pairs.parse_uevent(b"add@/devices/x/hidraw/hidraw13\0SUBSYSTEM=hidraw\0"))

    def test_every_machine_runs_it_at_boot(self) -> None:
        import build.lh_pair_joycons as step
        with fake_build() as build:
            step.setup_joycon_pairs()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-joycon-pairs").is_file())
            self.assertTrue(build.path(f"/etc/systemd/system/{step.UNIT}").is_file())
            self.assertEqual(build.chroot_commands, [f"systemctl enable {step.UNIT}"])
        hardware = (ROOT / "build/l_configure_hardware.py").read_text()
        before_hosts = hardware[:hardware.index("if hostname ==")]
        self.assertIn("joycon_pairs.setup_joycon_pairs()", before_hosts)

    def test_the_interface_and_the_sandbox_read_the_list_it_writes(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "controller_order", ROOT / "config/app/Digital Play Interface/play/controller_order.py")
        controller_order = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(controller_order)
        self.assertEqual(controller_order.PAIRS, joycon_pairs.PAIRS)
        sandbox = (ROOT / "config/app/lib/sandbox.sh").read_text()
        self.assertIn(f"SANDBOX_JOYCON_PAIRS=${{SANDBOX_JOYCON_PAIRS:-{joycon_pairs.PAIRS}}}", sandbox)


if __name__ == "__main__":
    unittest.main()

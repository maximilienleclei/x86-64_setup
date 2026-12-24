import importlib.util
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "config/app/lib/switch_controllers.py"
spec = importlib.util.spec_from_file_location("switch_controllers", SOURCE)
switch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(switch)

XBOX = "030000005e040000120b000017050000"
# An Xbox-style controller's bindings as SDL gives them: game controller button/axis -> its own input
PAD = {
    ("button", switch.SOUTH): ("button", 0), ("button", switch.EAST): ("button", 1),
    ("button", switch.WEST): ("button", 2), ("button", switch.NORTH): ("button", 3),
    ("button", switch.DPAD_UP): ("hat", 0, 1), ("button", switch.DPAD_LEFT): ("hat", 0, 8),
    ("axis", switch.LEFT_TRIGGER): ("axis", 2, -32768, 32767),
    ("axis", switch.LEFTX): ("axis", 0, -32768, 32767), ("axis", switch.LEFTY): ("axis", 1, -32768, 32767),
}


class BindingTests(unittest.TestCase):
    def test_switch_a_is_the_bottom_button_as_an_xbox_controllers_letters(self) -> None:
        values = switch.player_bindings(PAD, 0, XBOX)
        head = f"engine:sdl,port:0,guid:{XBOX}"
        self.assertEqual(values["button_a"], f"{head},button:0")  # South
        self.assertEqual(values["button_b"], f"{head},button:1")
        self.assertEqual(values["button_x"], f"{head},button:2")  # West
        self.assertEqual(values["button_y"], f"{head},button:3")
        self.assertEqual(values["button_dup"], f"{head},hat:0,direction:up")
        self.assertEqual(values["button_dleft"], f"{head},hat:0,direction:left")
        self.assertEqual(values["button_zl"], f"{head},axis:2,threshold:0.5,invert:+")
        self.assertEqual(values["lstick"], f"{head},axis_x:0,axis_y:1,offset_x:0.000000,offset_y:0.000000,"
                                           "invert_x:+,invert_y:+")
        self.assertEqual(values["button_home"], "[empty]")  # Not on this one
        self.assertEqual(values["rstick"], "[empty]")

    def test_a_direction_on_an_axis_half_is_pressed_towards_its_end(self) -> None:
        up = switch.input_param(("axis", 5, 0, -32768), 1, XBOX)  # The Steam Controller's pad: up is negative
        self.assertTrue(up.endswith(",axis:5,threshold:0.5,invert:-") and ",port:1," in up)

    def test_each_controller_a_player_in_order_the_rest_unplugged(self) -> None:
        keys = switch.controls([(XBOX, PAD), ("aa" * 16, PAD), (XBOX, PAD)])
        self.assertEqual((keys["player_0_connected"], keys["player_0_type"]), ("true", "0"))
        self.assertIn(f'port:0,guid:{XBOX}', keys["player_0_button_a"])
        self.assertIn(f'port:1,guid:{XBOX}', keys["player_2_button_a"])  # The second of its model
        self.assertIn(f'port:0,guid:{"aa" * 16}', keys["player_1_button_a"])
        self.assertTrue(keys["player_0_button_a"].startswith('"') and keys["player_0_button_a"].endswith('"'))
        self.assertEqual(keys["player_3_connected"], "false")
        self.assertNotIn("player_3_button_a", keys)  # (Its bindings left as they were)
        self.assertTrue(all(keys[k + "\\default"] == "false" for k in keys if not k.endswith("\\default")))


class IniTests(unittest.TestCase):
    def test_keys_replaced_in_place_and_new_ones_at_the_sections_end(self) -> None:
        text = "[UI]\nx=1\n\n[Controls]\nplayer_0_button_a=old\nother=keep\n\n[System]\ny=2\n"
        out = switch.update_ini(text, "Controls", {"player_0_button_a": "new", "player_1_connected": "true"})
        self.assertEqual(out, "[UI]\nx=1\n\n[Controls]\nplayer_0_button_a=new\nother=keep\n"
                              "player_1_connected=true\n\n[System]\ny=2\n")

    def test_a_file_without_the_section_gets_it(self) -> None:
        self.assertEqual(switch.update_ini("", "Controls", {"a\\default": "false", "a": "1"}),
                         "[Controls]\na\\default=false\na=1\n")
        self.assertEqual(switch.update_ini("[UI]\nx=1\n", "Controls", {"a": "1"}), "[UI]\nx=1\n\n[Controls]\na=1\n")


class StopTests(unittest.TestCase):
    def test_stopping_a_game_never_asks_once_it_has_run(self) -> None:
        text = switch.update_ini("[UI]\nconfirmStop\\default=true\nconfirmStop=0\n", "UI", switch.UI_SETTINGS)
        self.assertIn("confirmStop\\default=false\nconfirmStop=2\n", text)

if __name__ == "__main__":
    unittest.main()

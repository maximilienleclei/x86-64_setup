"""config/app/Proton/player_pads.py: the players' controllers as Steam Input pads, in their order."""

import importlib.util
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("player_pads", ROOT / "config/app/Proton/player_pads.py")
player_pads = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(player_pads)


class PlayersTests(unittest.TestCase):
    def test_each_players_controller_gets_its_players_pad_whatever_order_they_come_in(self) -> None:
        players = player_pads.Players(["/dev/input/event7", "/dev/input/event11", "/dev/input/event30"])
        self.assertEqual(players.connect(4, "/dev/input/event30"), 2)
        self.assertIsNone(players.connect(5, "/dev/input/event5"))  # Not a player's: no pad
        self.assertEqual(players.connect(1, "/dev/input/event7"), 0)
        self.assertEqual(players.connect(2, "/dev/input/event11"), 1)
        self.assertIsNone(players.connect(2, "/dev/input/event11"))  # Said again
        self.assertEqual([players.pad_of(i) for i in (1, 2, 4, 5)], [0, 1, 2, None])

    def test_a_controller_gone_leaves_its_pad_to_the_next_that_comes(self) -> None:
        players = player_pads.Players(["/dev/input/event7", "/dev/input/event11"])
        players.connect(1, "/dev/input/event7")
        players.connect(2, "/dev/input/event11")
        self.assertIsNone(players.connect(3, "/dev/input/event40"))  # Every pad taken
        self.assertEqual(players.disconnect(1), 0)
        self.assertIsNone(players.disconnect(1))
        self.assertIsNone(players.pad_of(1))
        self.assertEqual(players.connect(6, "/dev/input/event41"), 0)  # (It came back under another device)


class TranslateTests(unittest.TestCase):
    def test_sdls_buttons_sticks_and_triggers_are_the_xbox_360_pads(self) -> None:
        axis, down = player_pads.SDL_CONTROLLERAXISMOTION, player_pads.SDL_CONTROLLERBUTTONDOWN
        self.assertEqual(player_pads.translate(down, 0, 1), (player_pads.EV_KEY, player_pads.BTN_A, 1))
        self.assertEqual(player_pads.translate(down, 9, 1), (player_pads.EV_KEY, player_pads.BTN_TL, 1))
        self.assertEqual(player_pads.translate(axis, player_pads.LEFTY, -32768),
                         (player_pads.EV_ABS, player_pads.ABS_Y, -32768))
        self.assertEqual(player_pads.translate(axis, player_pads.TRIGGERRIGHT, 32767),
                         (player_pads.EV_ABS, player_pads.ABS_RZ, 255))
        self.assertIsNone(player_pads.translate(down, 15, 1))  # (A paddle, the share button: none on the pad)

    def test_the_triggers_and_the_d_pad_take_the_pads_ranges(self) -> None:
        self.assertEqual([player_pads.trigger(v) for v in (0, 16384, 32767)], [0, 128, 255])
        up, down, left = 11, 12, 13
        self.assertEqual(player_pads.hat({up}, player_pads.ABS_HAT0Y), -1)
        self.assertEqual(player_pads.hat({up, down}, player_pads.ABS_HAT0Y), 0)  # Both ways: centred
        self.assertEqual(player_pads.hat({left}, player_pads.ABS_HAT0X), -1)
        self.assertEqual(player_pads.hat(set(), player_pads.ABS_HAT0X), 0)

    def test_a_games_rumble_effect_is_read_from_the_kernels_struct(self) -> None:
        effect = struct.pack("Hh2x4xH2x2xHH", player_pads.FF_RUMBLE, 3, 250, 40000, 12000).ljust(48, b"\0")
        self.assertEqual(player_pads.effect(effect), (player_pads.FF_RUMBLE, 3, 250, 40000, 12000))
        self.assertEqual(player_pads.FF_UPLOAD.size, 104)  # struct uinput_ff_upload, as the ioctl numbers say
        self.assertEqual(player_pads.UI_BEGIN_FF_UPLOAD, 0xC06855C8)


class PadTests(unittest.TestCase):
    def test_wine_reads_each_pads_number_from_its_name_as_steam_inputs(self) -> None:
        self.assertEqual(player_pads.NAME.format(3), "Microsoft X-Box 360 pad 3")
        self.assertEqual((player_pads.VENDOR, player_pads.PRODUCT), (0x28DE, 0x11FF))


if __name__ == "__main__":
    unittest.main()

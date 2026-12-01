import importlib.machinery
import importlib.util
import io
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

_PATH = Path(__file__).parents[1] / "app/RetroArch states.py"
_loader = importlib.machinery.SourceFileLoader("retroarch_states", str(_PATH))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
states = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = states
_loader.exec_module(states)


def _rastate(mem: bytes) -> bytes:
    """A RetroArch state file around ``mem``, as RetroArch writes it."""
    padded = mem + bytes(-len(mem) % 8)
    return (b"RASTATE\x01" + b"MEM " + len(mem).to_bytes(4, "little") + padded
            + b"END " + bytes(4))


def _rzip(data: bytes, chunk: int = 16) -> bytes:
    out = io.BytesIO()
    out.write(b"#RZIPv\x01#" + chunk.to_bytes(4, "little") + len(data).to_bytes(8, "little"))
    for start in range(0, len(data), chunk):
        compressed = zlib.compress(data[start:start + chunk])
        out.write(len(compressed).to_bytes(4, "little") + compressed)
    return out.getvalue()


class StateFileTests(unittest.TestCase):
    def test_the_cores_data_comes_out_of_every_kind_of_state_file(self) -> None:
        mem = bytes(range(37))
        for name, raw in (
            ("plain", mem),  # From before RetroArch's container
            ("container", _rastate(mem)),
            ("compressed", _rzip(_rastate(mem))),
        ):
            with self.subTest(name):
                self.assertEqual(states.state_data(raw), mem)

    def test_a_container_without_the_cores_data_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            states.state_data(b"RASTATE\x01END " + bytes(4))


class MatchingTests(unittest.TestCase):
    def test_a_games_name_matches_retroarchs_spelling_of_it(self) -> None:
        # RetroArch writes "_" (Android) or keeps "∶" where the file name has a colon
        self.assertEqual(states._normal("Phoenix Wright_ Ace Attorney"), states._normal("Phoenix Wright: Ace Attorney"))
        self.assertEqual(states._normal("999∶ Nine Hours"), states._normal("999: Nine Hours"))

    def test_state_names(self) -> None:
        for name, game in (
            ("Metroid.state.auto", "Metroid"),
            ("Super Mario Bros..state1", "Super Mario Bros."),
            ("Akumajō Dracula.state", "Akumajō Dracula"),
        ):
            with self.subTest(name):
                self.assertEqual(states._STATE.match(name)["game"], game)
        self.assertIsNone(states._STATE.match("Metroid.state.auto.png"))

    def test_every_game_of_that_name_is_tried_until_one_loads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            (data / "states/Genesis Plus GX").mkdir(parents=True)
            (data / "states/Genesis Plus GX/Sonic.state.auto").write_bytes(b"x")
            games = {"sonic": [Path("/sd/Mark III/Sonic.sms"), Path("/sd/Mega Drive/Sonic.md")]}
            cores = {"Genesis Plus GX": Path("/cores/gpgx.so"), "Genesis Plus GX:extensions": "md|sms"}
            tried = []

            def sandboxed(arguments):
                tried.append(Path(arguments[2]).name)
                return {"result": "loaded" if arguments[2].endswith(".md") else "refused"}

            with (
                mock.patch.object(states, "DATA", data),
                mock.patch.object(states, "_core_names", return_value=cores),
                mock.patch.object(states, "_games", return_value=games),
                mock.patch.object(states, "_last_saved_by", return_value={}),
                mock.patch.object(states, "_sandboxed", side_effect=sandboxed),
                mock.patch("builtins.print") as printed,
            ):
                states.main([])
        self.assertEqual(tried, ["Sonic.sms", "Sonic.md"])
        self.assertIn("1 loaded", printed.call_args_list[-1].args[0])


if __name__ == "__main__":
    unittest.main()

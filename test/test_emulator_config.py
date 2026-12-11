import tomllib
import unittest
from pathlib import Path

from config.loader import load_config
from util.testing import fake_build

_EMULATORS = tomllib.loads((Path(__file__).parents[1] / "config/emulator.toml").read_text())


def _config(hostname: str):
    with fake_build():
        return load_config(hostname)


class EmulatorConfigTests(unittest.TestCase):
    def test_retroarch_and_its_files_install_on_every_host(self) -> None:
        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname):
                packages = set(_config(hostname).packages.extra)
                self.assertTrue(set(_EMULATORS["retroarch"]) <= packages)
                self.assertIn("libretro-core-info", packages)

    def test_no_core_comes_from_a_package(self) -> None:
        # Every core is the buildbot's, as on the Android devices (build/hd_retroarch_cores.py).
        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname):
                packages = _config(hostname).packages.extra
                self.assertEqual(
                    [p for p in packages if p.startswith("libretro-") and p not in _EMULATORS["retroarch"]],
                    [],
                )

    def test_each_host_takes_the_cores_its_hardware_runs(self) -> None:
        for hostname in ("desktop", "legion"):
            with self.subTest(hostname=hostname):
                # All but the DS and 3DS, played on the Deck and the phones
                self.assertEqual(_config(hostname).retroarch_cores,
                                 [c for c in _EMULATORS["cores"] if c not in ("melondsds", "azahar")])
        deck = _config("deck").retroarch_cores
        self.assertIn("dolphin", deck)
        self.assertIn("melondsds", deck)
        self.assertIn("azahar", deck)
        self.assertIn("pcsx2", deck)  # The PS2 at native resolution
        self.assertIn("cemu", deck)  # The Wii U
        self.assertNotIn("rpcs3", deck)
        macbook = _config("macbook").retroarch_cores
        self.assertIn("swanstation", macbook)
        self.assertIn("mame", macbook)  # Arcade: MAME, the one arcade core
        self.assertNotIn("fbneo", macbook)
        # The N64 and PSP measured at full speed there; the DS left to the Deck, the Dreamcast not measured
        for core in ("mupen64plus_next", "ppsspp"):
            self.assertIn(core, macbook)
        for core in ("melondsds", "flycast", "dolphin", "azahar"):
            self.assertNotIn(core, macbook)

    def test_digital_play_interface_finds_every_core(self) -> None:
        emulator = (Path(__file__).parents[1] / "config/app/Digital Play Interface/play/emulator.py").read_text()
        for core in _EMULATORS["cores"]:
            with self.subTest(core=core):
                self.assertIn(f'"{core}_libretro.so"', emulator)


if __name__ == "__main__":
    unittest.main()

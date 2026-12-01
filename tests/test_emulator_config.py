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
        # Every core is the buildbot's, as on the Android devices (step/hd_retroarch_cores.py).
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
                self.assertEqual(_config(hostname).retroarch_cores, _EMULATORS["cores"])
        deck = _config("deck").retroarch_cores
        self.assertIn("dolphin", deck)
        self.assertNotIn("pcsx2", deck)
        self.assertNotIn("azahar", deck)
        macbook = _config("macbook").retroarch_cores
        self.assertIn("mednafen_psx", macbook)
        self.assertNotIn("mame", macbook)

    def test_digital_play_interface_finds_every_core(self) -> None:
        emulator = (Path(__file__).parents[1] / "app/Digital Play Interface/play/emulator.py").read_text()
        for core in _EMULATORS["cores"]:
            if core in ("blastem", "mednafen_psx"):  # RetroArch's menu only
                continue
            with self.subTest(core=core):
                self.assertIn(f'"{core}_libretro.so"', emulator)


if __name__ == "__main__":
    unittest.main()

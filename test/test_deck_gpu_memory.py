import importlib
import unittest
from unittest.mock import patch

import build.lf_configure_deck_gpu_memory as deck_gpu_memory
from util.testing import fake_build

# build/__init__ re-exports the step functions under their module names.
hardware = importlib.import_module("build.l_configure_hardware")


class DeckGpuMemoryTests(unittest.TestCase):
    def test_option_lands_in_modprobe_and_initramfs_is_rebuilt(self):
        with fake_build() as build:
            deck_gpu_memory.setup_deck_gpu_memory()
            text = build.read("/etc/modprobe.d/ttm-gpu-memory.conf")
            self.assertIn("options ttm pages_limit=3145728 page_pool_size=3145728", text)
            self.assertEqual(3145728 * 4096, 12 * 1024**3)
            self.assertIn("mkinitcpio -P", build.chroot_commands)

    def test_only_the_deck_gets_it(self):
        for host in ("desktop", "legion", "macbook", "deck"):
            with self.subTest(host=host), patch.object(deck_gpu_memory, "setup_deck_gpu_memory") as setup, \
                    patch.multiple(hardware, desktop_io=unittest.mock.DEFAULT, keyboard=unittest.mock.DEFAULT,
                                   logind=unittest.mock.DEFAULT, battery=unittest.mock.DEFAULT,
                                   legion_gpu=unittest.mock.DEFAULT,
                                   deck_steam_button=unittest.mock.DEFAULT, joycon_pairs=unittest.mock.DEFAULT):
                hardware.l_configure_hardware(host, kernel="linux")
                self.assertEqual(setup.called, host == "deck")


if __name__ == "__main__":
    unittest.main()

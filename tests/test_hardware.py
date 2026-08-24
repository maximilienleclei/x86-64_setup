import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

hardware = importlib.import_module("step.l_configure_hardware")


class HardwareTests(unittest.TestCase):
    def test_objcopy_falls_back_to_binutils(self) -> None:
        def which(executable: str) -> str | None:
            return "/usr/bin/objcopy" if executable == "objcopy" else None

        with patch.object(hardware.shutil, "which", side_effect=which):
            self.assertEqual(hardware._find_objcopy(), "/usr/bin/objcopy")

    def test_objcopy_requires_a_supported_tool(self) -> None:
        with patch.object(hardware.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Neither llvm-objcopy"):
                hardware._find_objcopy()

    def test_finds_installed_and_dkms_module_copies(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            installed = root / "usr/lib/modules"
            dkms = root / "var/lib/dkms"
            (installed / "6.1-cachyos-lts/updates/dkms").mkdir(parents=True)
            (dkms / "applesmc-next/0.1.6/6.1-cachyos-lts/x86_64/module").mkdir(
                parents=True
            )
            installed_sbs = installed / "6.1-cachyos-lts/updates/dkms/sbs.ko.zst"
            dkms_applesmc = dkms / (
                "applesmc-next/0.1.6/6.1-cachyos-lts/x86_64/module/applesmc.ko.zst"
            )
            installed_sbs.write_bytes(b"installed")
            dkms_applesmc.write_bytes(b"built")

            self.assertEqual(
                hardware._find_apple_dkms_modules(installed, dkms),
                [installed_sbs, dkms_applesmc],
            )


if __name__ == "__main__":
    unittest.main()

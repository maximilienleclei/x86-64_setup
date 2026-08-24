import importlib
import unittest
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


if __name__ == "__main__":
    unittest.main()

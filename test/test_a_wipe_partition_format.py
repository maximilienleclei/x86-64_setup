"""build/a_wipe_partition_format.py: LUKS gets the password build.py asked for."""

import importlib
import unittest
from pathlib import Path
from unittest.mock import patch

wipe = importlib.import_module("build.a_wipe_partition_format")


class SetupLuksTests(unittest.TestCase):
    def test_luks_uses_the_given_password_without_asking(self) -> None:
        key_files: list[str] = []

        def record(command: str) -> None:
            key_files.append(Path(command.split("--key-file ")[1].split()[0]).read_text())

        with patch.object(wipe, "run_cmd", side_effect=record):
            wipe._setup_luks("/dev/nvme0n1", "one password")

        self.assertEqual(key_files, ["one password", "one password"])
        self.assertFalse(hasattr(wipe, "getpass"))


if __name__ == "__main__":
    unittest.main()

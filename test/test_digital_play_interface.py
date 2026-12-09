"""The Digital Play Interface's own test (config/app/Digital Play Interface, pytest),
run with its venv, offscreen. Skipped where the venv isn't made yet (run.sh
makes it on the interface's first start)."""

import os
import subprocess
import unittest
from pathlib import Path

INTERFACE = Path(__file__).resolve().parents[1] / "config/app/Digital Play Interface"
VENV_PYTHON = Path("/home/max/app/Digital Play Interface/venv/bin/python")


class DigitalPlayInterfaceTests(unittest.TestCase):
    @unittest.skipUnless(VENV_PYTHON.exists(), f"no interface venv at {VENV_PYTHON}")
    def test_interface_tests_pass(self) -> None:
        result = subprocess.run(
            [str(VENV_PYTHON), "-m", "pytest", "-q", "-p", "no:cacheprovider"],
            cwd=INTERFACE, capture_output=True, text=True,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        )
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])

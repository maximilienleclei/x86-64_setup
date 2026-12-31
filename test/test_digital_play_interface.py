"""The Digital Play Interface's own test (config/app/Digital Play Interface, pytest),
run with its venv, offscreen. Skipped where the venv isn't made yet (run.sh
makes it on the interface's first start).

Its test files are split into SHARDS parts, one test class each, which test.py runs at the
same time (one pytest run of them all takes most of the suite's time). A file is found as
pytest finds it (pytest.ini: *_test.py under the interface, its default folders skipped).
"""

import os
import subprocess
import unittest
from pathlib import Path

INTERFACE = Path(__file__).resolve().parents[1] / "config/app/Digital Play Interface"
VENV_PYTHON = Path("/home/max/app/Digital Play Interface/venv/bin/python")
SHARDS = 8
_SKIPPED = {"venv", "build", "dist", "node_modules", "CVS", "_darcs", "{arch}", "__pycache__"}


def test_files() -> list[str]:
    """The interface's test files, relative to it, as pytest collects them."""
    return sorted(
        str(path.relative_to(INTERFACE)) for path in INTERFACE.rglob("*_test.py")
        if not any(part.startswith(".") or part in _SKIPPED or part.endswith(".egg")
                   for part in path.relative_to(INTERFACE).parts)
    )


def _run(files: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(VENV_PYTHON), "-m", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=INTERFACE, capture_output=True, text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )


def _shard_class(index: int) -> type:
    @unittest.skipUnless(VENV_PYTHON.exists(), f"no interface venv at {VENV_PYTHON}")
    def test_interface_tests_pass(self) -> None:
        files = test_files()[index::SHARDS]
        if not files:
            self.skipTest("no test file in this part")
        result = _run(files)
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])

    return type(f"DigitalPlayInterfacePart{index + 1}Tests", (unittest.TestCase,),
                {"test_interface_tests_pass": test_interface_tests_pass, "__module__": __name__})


for _index in range(SHARDS):
    globals()[f"DigitalPlayInterfacePart{_index + 1}Tests"] = _shard_class(_index)


class ShardTests(unittest.TestCase):
    def test_every_test_file_is_in_one_part(self) -> None:
        files = test_files()
        parts = [files[i::SHARDS] for i in range(SHARDS)]
        self.assertEqual(sorted(f for part in parts for f in part), files)
        self.assertTrue(files, "no test file found in the interface")

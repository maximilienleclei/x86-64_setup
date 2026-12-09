"""Static checks: ruff for Python, shellcheck for shell scripts.

Both tools come from ``packages.extra`` in ``config/base.toml``. On a machine
where one is not installed yet, its test is skipped (shown as ``s``).

* Python rules: ``ruff.toml`` in the repository root.
* Shell: every tracked ``*.sh`` file and every tracked file whose first line
  is a ``sh``/``bash`` shebang, at severity "warning" and above. Launchers
  name the library they load with ``# shellcheck source=config/app/lib/sandbox.sh``
  so that shellcheck also checks the variables that library sets.

To silence a finding that is intended, put ``# shellcheck disable=SCxxxx``
(shell) or ``# noqa: <rule>`` (Python) on the line, with the reason.
"""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SHELL_SHEBANG = re.compile(rb"^#!.*\b(?:ba)?sh\b")


def _tracked_files() -> list[Path]:
    output = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        check=True,
    ).stdout
    paths = (PROJECT_ROOT / name.decode() for name in output.split(b"\0") if name)
    return [path for path in paths if path.is_file()]


def shell_scripts() -> list[Path]:
    scripts = []
    for path in _tracked_files():
        if path.suffix == ".sh":
            scripts.append(path)
            continue
        with path.open("rb") as stream:
            if _SHELL_SHEBANG.match(stream.readline(128)):
                scripts.append(path)
    return scripts


class LintTests(unittest.TestCase):
    def _run(self, command: list[str]) -> None:
        result = subprocess.run(
            command, cwd=PROJECT_ROOT, capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            self.fail(f"{command[0]} reported:\n{result.stdout}{result.stderr}")

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_python_passes_ruff(self) -> None:
        self._run(["ruff", "check", "--no-cache", "--output-format", "concise", "."])

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck is not installed")
    def test_shell_scripts_pass_shellcheck(self) -> None:
        scripts = [str(path.relative_to(PROJECT_ROOT)) for path in shell_scripts()]
        self.assertGreater(len(scripts), 40)
        self._run(
            ["shellcheck", "--severity=warning", "--external-sources", "--format=gcc"]
            + scripts
        )

    def test_shell_script_discovery_finds_launchers_and_hooks(self) -> None:
        names = {str(path.relative_to(PROJECT_ROOT)) for path in shell_scripts()}
        for expected in (
            "config/app/Signal/Signal.sh",
            "config/app/lib/sandbox.sh",
            "config/system/mkinitcpio/impermanence/hook",
        ):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()

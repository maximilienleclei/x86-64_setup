import os
import subprocess
import sys
import unittest
from pathlib import Path


class PythonRuntimeTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    dropbox_root = Path("/home/max/cloud/Proton Drive")

    def test_bashrc_sets_runtime_paths_before_noninteractive_return(self) -> None:
        bashrc = (self.project_root / "home_file/all/.bashrc").read_text()
        noninteractive_guard = bashrc.index(
            "# If not running interactively, don't do anything else"
        )

        for setting in (
            "export PYTHONPYCACHEPREFIX=/home/max/.cache/python",
            "export XDG_CACHE_HOME=/home/max/.cache",
            "export TMPDIR=/tmp",
            "unset PYTHONDONTWRITEBYTECODE",
        ):
            self.assertLess(bashrc.index(setting), noninteractive_guard)

    def test_build_entrypoint_replaces_dropbox_runtime_paths(self) -> None:
        environment = os.environ.copy()
        environment.update(
            {
                "PYTHONPYCACHEPREFIX": str(self.dropbox_root / ".cache/python"),
                "XDG_CACHE_HOME": str(self.dropbox_root / ".cache"),
                "TMPDIR": str(self.dropbox_root / "temp"),
            }
        )
        # Python applies PYTHONPYCACHEPREFIX before the entrypoint can run.
        # Suppress only that interpreter-startup compilation while testing
        # that the entrypoint replaces the unsafe locations.
        environment["PYTHONDONTWRITEBYTECODE"] = "1"

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import build, os, sys; "
                    "print(sys.pycache_prefix); "
                    "print(os.environ['XDG_CACHE_HOME']); "
                    "print(os.environ['TMPDIR'])"
                ),
            ],
            cwd=self.project_root,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        paths = [Path(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(paths), 3)
        for path in paths:
            self.assertFalse(path.resolve().is_relative_to(self.dropbox_root))

    def test_sync_entrypoint_configures_runtime_before_project_imports(self) -> None:
        environment = os.environ.copy()
        environment.update(
            {
                "PYTHONPYCACHEPREFIX": str(self.dropbox_root / ".cache/python"),
                "XDG_CACHE_HOME": str(self.dropbox_root / ".cache"),
                "TMPDIR": str(self.dropbox_root / "temp"),
            }
        )
        environment["PYTHONDONTWRITEBYTECODE"] = "1"

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os, sys, sync_home_files; "
                    "print(sys.pycache_prefix); "
                    "print(os.environ['XDG_CACHE_HOME']); "
                    "print(os.environ['TMPDIR'])"
                ),
            ],
            cwd=self.project_root,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        paths = [Path(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(paths), 3)
        for path in paths:
            self.assertFalse(path.resolve().is_relative_to(self.dropbox_root))

    def test_live_installer_uses_external_runtime_locations(self) -> None:
        live_installer = (
            self.project_root / "arch_iso_setup/live_install.sh"
        ).read_text()

        self.assertIn(
            'export PYTHONPYCACHEPREFIX="$live_runtime_root/python"',
            live_installer,
        )
        self.assertIn('log_dir="$payload_dir/logs"', live_installer)
        self.assertNotIn("path_is_inside_dropbox", live_installer)


if __name__ == "__main__":
    unittest.main()

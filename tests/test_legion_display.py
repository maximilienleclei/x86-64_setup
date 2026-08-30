import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class LegionDisplayTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    script = project_root / "home_file/legion/.local/bin/display-tv"
    autostart = project_root / "home_file/legion/.config/autostart/legion-display-tv.desktop"

    def _run_profile(self, outputs: list[dict[str, object]]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            fake_bin = temporary_path / "bin"
            fake_bin.mkdir()
            arguments_path = temporary_path / "arguments"
            doctor = fake_bin / "kscreen-doctor"
            doctor.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--json\" ]; then\n"
                f"  printf '%s' '{json.dumps({'outputs': outputs})}'\n"
                "else\n"
                f"  printf '%s\\n' \"$@\" > '{arguments_path}'\n"
                "fi\n"
            )
            doctor.chmod(0o755)

            environment = os.environ.copy()
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
            subprocess.run(
                [sys.executable, str(self.script)],
                check=True,
                env=environment,
            )

            return arguments_path.read_text().splitlines()

    def test_hdmi_tv_is_the_only_enabled_output(self) -> None:
        arguments = self._run_profile(
            [
                {"name": "eDP-1", "connected": True, "enabled": True},
                {"name": "HDMI-A-1", "connected": True, "enabled": False},
                {"name": "DP-1", "connected": True, "enabled": True},
            ]
        )

        self.assertEqual(
            arguments,
            [
                "output.eDP-1.disable",
                "output.HDMI-A-1.enable",
                "output.DP-1.disable",
            ],
        )

    def test_unplugged_tv_restores_the_internal_panel(self) -> None:
        arguments = self._run_profile(
            [
                {"name": "eDP-1", "connected": True, "enabled": False},
                {"name": "HDMI-A-1", "connected": False, "enabled": True},
                {"name": "DP-1", "connected": True, "enabled": True},
            ]
        )

        self.assertEqual(
            arguments,
            ["output.eDP-1.enable", "output.DP-1.disable"],
        )

    def test_autostart_runs_the_hotplug_watcher(self) -> None:
        desktop_entry = self.autostart.read_text()

        self.assertIn(
            "Exec=/usr/bin/python /home/max/.local/bin/display-tv --watch",
            desktop_entry,
        )
        self.assertIn("OnlyShowIn=KDE;", desktop_entry)


if __name__ == "__main__":
    unittest.main()

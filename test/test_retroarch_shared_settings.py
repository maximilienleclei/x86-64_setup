"""build/nh_retroarch_shared_settings.py: the per-platform RetroArch settings chosen in the repository
(config/app/RetroArch/shared/), written into the shared folder."""

import re
import tempfile
import unittest
from pathlib import Path

import build.nh_retroarch_shared_settings as shared

ROOT = Path(__file__).resolve().parents[1]
# The shaders the presets use: the shared folder's (newer than the libretro-shaders-slang package)
SHADERS = Path("/home/max/consume/play/digital/app/RetroArch/shaders/shaders_slang")


class SharedSettingsTests(unittest.TestCase):
    def write(self, files: dict[str, str] | None = None) -> tuple[Path, list[str]]:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder))
        for name, text in (files or {}).items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        return folder, shared.write_shared_settings("max", folder)

    def test_an_empty_folder_gets_every_file(self) -> None:
        folder, changed = self.write()
        expected = sorted(str(p.relative_to(shared.SOURCE)) for p in shared.SOURCE.rglob("*") if p.is_file())
        self.assertEqual(sorted(changed), expected)
        self.assertEqual((folder / "global.slangp").read_text(), (shared.SOURCE / "global.slangp").read_text())
        # A second build changes nothing
        self.assertEqual(shared.write_shared_settings("max", folder), [])

    def test_options_the_repository_names_are_set_the_others_kept(self) -> None:
        folder, _ = self.write({"SameBoy/SameBoy.opt": 'sameboy_rtc = "accurate"\nsameboy_mono_palette = "greyscale"\n'})
        options = shared.settings((folder / "SameBoy/SameBoy.opt").read_text())
        self.assertEqual(options["sameboy_mono_palette"], "lime")
        self.assertEqual(options["sameboy_rtc"], "accurate")  # Not the repository's: left as it was

    def test_every_override_keeps_save_states_off_and_its_own_settings(self) -> None:
        folder, _ = self.write({"SwanStation/SwanStation.cfg": 'video_scale = "3"\nsavestate_auto_load = "true"\n'})
        override = shared.settings((folder / "SwanStation/SwanStation.cfg").read_text())
        self.assertEqual(override["savestate_auto_load"], "false")
        self.assertEqual(override["input_libretro_device_p1"], "261")
        self.assertEqual(override["video_scale"], "3")
        for cfg in shared.SOURCE.glob("*/*.cfg"):
            with self.subTest(core=cfg.parent.name):
                written = shared.settings((folder / cfg.relative_to(shared.SOURCE)).read_text())
                self.assertEqual(written["savestate_auto_save"], "false")
                self.assertEqual(written["rewind_enable"], "false")

    def test_a_missing_folder_is_skipped(self) -> None:
        self.assertEqual(shared.write_shared_settings("max", Path("/nonexistent/RetroArch/config")), [])

    def test_only_the_desktop_writes_them(self) -> None:
        apps = (ROOT / "build/n_setup_apps.py").read_text()
        desktop = apps[apps.index('if hostname == "desktop":'):apps.index("    else:", apps.index('if hostname == "desktop":'))]
        self.assertIn("retroarch_shared.write_shared_settings(username)", desktop)

    def test_every_preset_points_at_a_shader_that_exists(self) -> None:
        if not SHADERS.is_dir():
            self.skipTest(f"{SHADERS} isn't installed here")
        for preset in shared.SOURCE.rglob("*.slangp"):
            with self.subTest(preset=str(preset.relative_to(shared.SOURCE))):
                references = re.findall(r'^#reference "([^"]+)"', preset.read_text(), re.M)
                self.assertTrue(references)
                for reference in references:
                    # As the shared folder lays it out: config/<core>/x.slangp -> ../../shaders/shaders_slang/...
                    self.assertIn("shaders/shaders_slang/", reference)
                    self.assertTrue((SHADERS / reference.split("shaders/shaders_slang/", 1)[1]).is_file(), reference)


if __name__ == "__main__":
    unittest.main()

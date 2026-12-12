"""config/app/RetroArch/shared_settings.py: the per-platform RetroArch settings chosen in the
repository (config/app/RetroArch/shared/), written into the shared folder by the desktop's
x86-64-setup-retroarch-settings service."""

import re
import tempfile
import unittest
from pathlib import Path

import importlib.util

from util.testing import fake_build

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("shared_settings", ROOT / "config/app/RetroArch/shared_settings.py")
shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared)
SOURCE = ROOT / "config/app/RetroArch/shared"  # The repository's, not the installed copy
NO_SAVE_STATES = ROOT / "config/app/RetroArch/no-save-states.cfg"
# The shaders the presets use: the shared folder's (newer than the libretro-shaders-slang package)
SHADERS = Path("/home/max/consume/play/digital/app/RetroArch/shaders/shaders_slang")


class SharedSettingsTests(unittest.TestCase):
    def write(self, files: dict[str, str] | None = None) -> tuple[Path, list[str]]:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder))
        for name, text in (files or {}).items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        return folder, shared.write_shared_settings(SOURCE, folder, NO_SAVE_STATES)

    def test_an_empty_folder_gets_every_file(self) -> None:
        folder, changed = self.write()
        expected = sorted(str(p.relative_to(SOURCE)) for p in SOURCE.rglob("*") if p.is_file())
        self.assertEqual(sorted(changed), expected)
        self.assertEqual((folder / "global.slangp").read_text(), (SOURCE / "global.slangp").read_text())
        # A second run changes nothing
        self.assertEqual(shared.write_shared_settings(SOURCE, folder, NO_SAVE_STATES), [])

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
        for cfg in SOURCE.glob("*/*.cfg"):
            if shared.AUTOCONFIG in cfg.parts:
                continue
            with self.subTest(core=cfg.parent.name):
                written = shared.settings((folder / cfg.relative_to(SOURCE)).read_text())
                self.assertEqual(written["savestate_auto_save"], "false")
                self.assertEqual(written["rewind_enable"], "false")

    def test_a_controller_profile_is_written_as_it_is_not_as_an_override(self) -> None:
        folder, _ = self.write()
        for profile in (SOURCE / "autoconfig").rglob("*.cfg"):
            with self.subTest(profile=profile.name):
                self.assertEqual((folder / profile.relative_to(SOURCE)).read_text(), profile.read_text())

    def test_the_flippad_plays_by_the_position_of_its_buttons(self) -> None:
        # Its USB HID order is by label, Nintendo's: its right button (A) reaches Android as
        # BUTTON_A (96), its bottom one (B) as BUTTON_B (97); RetroPad B is the bottom button
        profile = shared.settings((SOURCE / "autoconfig/android/8BitDo_FlipPad_USB.cfg").read_text())
        self.assertEqual((profile["input_vendor_id"], profile["input_product_id"]), ("11720", "12322"))
        buttons = {key: profile[f"input_{key}_btn"] for key in ("b", "a", "y", "x")}
        self.assertEqual(buttons, {"b": "97", "a": "96", "y": "100", "x": "99"})

    def test_a_missing_folder_is_skipped(self) -> None:
        self.assertEqual(shared.write_shared_settings(SOURCE, Path("/nonexistent/RetroArch/config"), NO_SAVE_STATES), [])

    def test_the_build_installs_them_and_only_the_desktop_runs_the_service(self) -> None:
        import build.nb_setup_app_services as services
        with fake_build() as build:
            services.setup_retroarch_settings()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-retroarch-settings").is_file())
            self.assertEqual(
                build.path("/usr/local/share/x86-64-setup/retroarch/shared/SameBoy/SameBoy.opt").read_text(),
                (SOURCE / "SameBoy/SameBoy.opt").read_text(),
            )
            self.assertTrue(build.path(
                "/etc/systemd/user/x86-64-setup-proton-drive-ready.service.wants/x86-64-setup-retroarch-settings.service"
            ).is_symlink())
        apps = (ROOT / "build/n_setup_apps.py").read_text()
        desktop = apps[apps.index('if hostname == "desktop":'):apps.index("    else:", apps.index('if hostname == "desktop":'))]
        self.assertIn("services.setup_retroarch_settings()", desktop)
        self.assertEqual(apps.count("setup_retroarch_settings"), 1)

    def test_every_preset_points_at_a_shader_that_exists(self) -> None:
        if not SHADERS.is_dir():
            self.skipTest(f"{SHADERS} isn't installed here")
        for preset in SOURCE.rglob("*.slangp"):
            with self.subTest(preset=str(preset.relative_to(SOURCE))):
                text = preset.read_text()
                # A preset names its shaders by a reference to another preset or pass by pass
                references = re.findall(r'^#reference "([^"]+)"', text, re.M)
                references += re.findall(r'^shader\d+ = "([^"]+)"', text, re.M)
                self.assertTrue(references)
                for reference in references:
                    # As the shared folder lays it out: config/<core>/x.slangp -> ../../shaders/shaders_slang/...
                    self.assertIn("shaders/shaders_slang/", reference)
                    self.assertTrue((SHADERS / reference.split("shaders/shaders_slang/", 1)[1]).is_file(), reference)

    def test_every_pc_preset_replaces_a_shared_one_and_points_at_a_shader_that_exists(self) -> None:
        # The launcher binds a PC's own preset over the shared one of the same name: it must exist
        for preset in sorted(ROOT.glob("config/host/*/retroarch/**/*.slangp")):
            folder = next(parent for parent in preset.parents if parent.name == "retroarch")
            relative = preset.relative_to(folder)
            with self.subTest(preset=str(preset.relative_to(ROOT))):
                self.assertTrue((SOURCE / relative).is_file(), f"no shared {relative}")
                references = re.findall(r'^#reference "([^"]+)"', preset.read_text(), re.M)
                self.assertEqual(len(references), 1)
                (reference,) = references
                if "shaders/shaders_slang/" in reference:
                    if SHADERS.is_dir():
                        self.assertTrue((SHADERS / reference.split("shaders/shaders_slang/", 1)[1]).is_file(), reference)
                else:
                    # Another preset of the same PC's (its CRT one)
                    self.assertEqual(reference, "../global.slangp")
                    self.assertTrue((folder / "global.slangp").is_file())

    def test_every_nintendo_core_has_nintendos_a_on_the_bottom_button(self) -> None:
        # RetroPad B (id 0) is the bottom button, RetroPad A (id 8) the right one: each Nintendo core
        # that has Nintendo's A on RetroPad A gets it from the bottom button, for every player
        pc = shared.settings((ROOT / "config/app/RetroArch/pc-settings.cfg").read_text())
        self.assertEqual(pc["input_joypad_driver"], "sdl2")
        for core in ("Snes9x", "Mesen", "SameBoy", "mGBA", "melonDS DS", "Azahar", "dolphin-emu", "Cemu"):
            with self.subTest(core=core):
                self.assertTrue((SOURCE / core).is_dir(), f"{core} isn't a shared core folder")
                remap = shared.settings((SOURCE / f"remaps/{core}/{core}.rmp").read_text())
                for player in range(1, 9):  # input_max_users
                    self.assertEqual(remap[f"input_player{player}_btn_b"], "8")
                    self.assertEqual(remap[f"input_player{player}_btn_a"], "0")
                    self.assertEqual(pc[f"input_player{player}_b_btn"], "0")  # SDL's A, the bottom button
                    self.assertEqual(pc[f"input_player{player}_a_btn"], "1")


if __name__ == "__main__":
    unittest.main()

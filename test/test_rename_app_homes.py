import importlib
import os
import unittest
from unittest.mock import patch

from config.apps import RENAMED_APP_HOMES, app_home_names
from util.testing import fake_build

app_homes = importlib.import_module("build.ma_rename_app_homes")


class RenameAppHomesTests(unittest.TestCase):
    def test_folder_moves_and_its_own_paths_follow(self) -> None:
        with fake_build() as build:
            claude = build.home() / "app/claude"
            (claude / ".local/share/claude/versions").mkdir(parents=True)
            (claude / ".local/share/claude/versions/2.1").write_text("binary")
            (claude / ".local/bin").mkdir(parents=True)
            (claude / ".local/bin/claude").symlink_to("/home/max/app/claude/.local/share/claude/versions/2.1")
            (claude / "settings.json").write_text('{"dir": "/home/max/app/claude/plugins", "x": "/home/max/app/claudex"}')
            (claude / "projects").mkdir()
            (claude / "projects/old.json").write_text("/home/max/app/claude/kept")

            app_homes.rename_app_homes("max")

            new = build.home() / "app/Claude Code"
            self.assertEqual(
                os.readlink(new / ".local/bin/claude"),
                "/home/max/app/Claude Code/.local/share/claude/versions/2.1",
            )
            self.assertEqual(
                (new / "settings.json").read_text(),
                '{"dir": "/home/max/app/Claude Code/plugins", "x": "/home/max/app/claudex"}',
            )
            self.assertEqual((new / "projects/old.json").read_text(), "/home/max/app/claude/kept")
            # The running system's programs still find it until the reboot.
            self.assertEqual(os.readlink(claude), "Claude Code")

    def test_a_second_build_changes_nothing(self) -> None:
        with fake_build() as build:
            (build.home() / "app/adb/.android").mkdir(parents=True)

            app_homes.rename_app_homes("max")
            app_homes.rename_app_homes("max")

            self.assertTrue((build.home() / "app/Android Debug Bridge/.android").is_dir())
            self.assertTrue((build.home() / "app/adb").is_symlink())

    def test_steamcmd_home_replaces_the_old_install(self) -> None:
        with fake_build() as build:
            (build.home() / "app/steamcmd/.steam").mkdir(parents=True)
            (build.home() / "app/SteamCMD").mkdir()
            (build.home() / "app/SteamCMD/steamcmd.sh").write_text("old install")

            app_homes.rename_app_homes("max")

            new = build.home() / "app/SteamCMD"
            self.assertTrue((new / ".steam").is_dir())
            self.assertFalse((new / "steamcmd.sh").exists())

    def test_tray_settings_join_syncthing(self) -> None:
        with fake_build() as build:
            (build.home() / "app/Syncthing").mkdir(parents=True)
            (build.home() / "app/Syncthing/config.xml").write_text("syncthing")
            (build.home() / "app/SyncthingTray/.config").mkdir(parents=True)
            (build.home() / "app/SyncthingTray/.config/syncthingtray.ini").write_text("tray")

            app_homes.rename_app_homes("max")

            syncthing = build.home() / "app/Syncthing"
            self.assertEqual((syncthing / "config.xml").read_text(), "syncthing")
            self.assertEqual((syncthing / ".config/syncthingtray.ini").read_text(), "tray")
            self.assertEqual(os.readlink(build.home() / "app/SyncthingTray"), "Syncthing")

    def test_a_folder_the_merge_makes_belongs_to_the_folder_merged(self) -> None:
        # The build runs as root: the tray's .config, made in Syncthing's home, was root's, and Syncthing's
        # setup (run as the user) could no longer write the tray's settings
        with fake_build() as build:
            (build.home() / "app/Syncthing").mkdir(parents=True)
            (build.home() / "app/SyncthingTray/.config").mkdir(parents=True)
            (build.home() / "app/SyncthingTray/.config/syncthingtray.ini").write_text("tray")
            owner = (build.home() / "app/SyncthingTray/.config").stat()

            with patch.object(app_homes.os, "chown") as chown:
                app_homes.rename_app_homes("max")

            chown.assert_any_call(build.home() / "app/Syncthing/.config", owner.st_uid, owner.st_gid)

    def test_llama_cpp_moves_into_local_ai_with_its_library_path(self) -> None:
        with fake_build() as build:
            (build.home() / "app/llm/models").mkdir(parents=True)
            (build.home() / "app/llm/verified").mkdir()
            (build.home() / "app/llm/verified/a.json").write_text('{"path": "/home/max/app/llama.cpp/m.gguf"}')
            bin_dir = build.home() / "app/llama.cpp/build-vulkan-1/bin"
            bin_dir.mkdir(parents=True)
            elf = b"\x7fELF" + b"\0" * 12 + b"\x02\0" + b"/home/max/app/llama.cpp/build-vulkan-1/bin"
            (bin_dir / "llama-server").write_bytes(elf)
            (bin_dir / "llama.o").write_bytes(b"\x7fELF" + b"\0" * 12 + b"\x01\0" + b"/home/max/app/llama.cpp")

            with patch.object(app_homes, "chroot") as chroot:
                chroot.return_value.output = "/home/max/app/llama.cpp/build-vulkan-1/bin\n"
                app_homes.rename_app_homes("max")

            local_ai = build.home() / "app/LLM Serve"
            self.assertTrue((local_ai / "models").is_dir())
            # Its download receipts follow llama.cpp, which moved after it.
            self.assertEqual(
                (local_ai / "verified/a.json").read_text(),
                '{"path": "/home/max/app/LLM Serve/llama.cpp/m.gguf"}',
            )
            self.assertTrue((local_ai / "llama.cpp/build-vulkan-1/bin/llama-server").is_file())
            self.assertEqual(os.readlink(build.home() / "app/llama.cpp"), "LLM Serve/llama.cpp")
            binary = "'/home/max/app/LLM Serve/llama.cpp/build-vulkan-1/bin/llama-server'"
            commands = [c.args[0] for c in chroot.call_args_list]
            self.assertIn(f"patchelf --print-rpath {binary}", commands)
            self.assertIn(
                f"patchelf --set-rpath '/home/max/app/LLM Serve/llama.cpp/build-vulkan-1/bin' {binary}",
                commands,
            )
            self.assertFalse(any("llama.o" in c for c in commands))  # Object files: no

    def test_local_ai_becomes_llm_serve_with_its_engine(self) -> None:
        with fake_build() as build:
            (build.home() / "app/Local AI/models").mkdir(parents=True)
            (build.home() / "app/Local AI/llama.cpp").mkdir()
            (build.home() / "app/Local AI/state.json").write_text('{"model": "/home/max/app/Local AI/models/m"}')

            with patch.object(app_homes, "chroot") as chroot:
                chroot.return_value.output = ""
                app_homes.rename_app_homes("max")

            new = build.home() / "app/LLM Serve"
            self.assertTrue((new / "models").is_dir())
            self.assertTrue((new / "llama.cpp").is_dir())
            self.assertEqual((new / "state.json").read_text(), '{"model": "/home/max/app/LLM Serve/models/m"}')
            self.assertEqual(os.readlink(build.home() / "app/Local AI"), "LLM Serve")

    def test_local_ai_inference_becomes_llm_serve(self) -> None:
        # What legion holds after a build of the few hours it was named so: the folder, and a link at Local AI
        with fake_build() as build:
            (build.home() / "app/local_ai_inference/models").mkdir(parents=True)
            (build.home() / "app/Local AI").symlink_to("local_ai_inference")

            with patch.object(app_homes, "chroot") as chroot:
                chroot.return_value.output = ""
                app_homes.rename_app_homes("max")

            self.assertTrue((build.home() / "app/LLM Serve/models").is_dir())
            self.assertEqual(os.readlink(build.home() / "app/local_ai_inference"), "LLM Serve")

    def test_two_real_folders_stop_the_build(self) -> None:
        with fake_build() as build:
            (build.home() / "app/codex").mkdir(parents=True)
            (build.home() / "app/Codex CLI").mkdir()

            with self.assertRaises(RuntimeError):
                app_homes.rename_app_homes("max")

    def test_the_boot_removes_the_old_names(self) -> None:
        with fake_build() as build:
            app_homes.rename_app_homes("max")

            self.assertEqual(
                build.read(app_homes.OLD_NAMES_FILE).splitlines(), list(RENAMED_APP_HOMES)
            )
            self.assertIn(
                "systemctl enable x86-64-setup-remove-old-app-links.service",
                build.chroot_commands,
            )
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-remove-old-app-links").is_file())

    def test_no_new_name_is_an_old_one(self) -> None:
        for old in RENAMED_APP_HOMES:
            self.assertNotIn(old, app_home_names())


if __name__ == "__main__":
    unittest.main()

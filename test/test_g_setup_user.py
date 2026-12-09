import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

setup_user = importlib.import_module("build.g_setup_user")


class SetupUserTests(unittest.TestCase):
    def test_setup_user_prepares_writable_xdg_home_directories(self) -> None:
        with patch.object(setup_user, "chroot") as chroot, patch.object(
            setup_user, "run_cmd"
        ), patch.object(setup_user, "mounts_under", return_value=[]):
            setup_user.g_setup_user("max", "password-hash")

        chroot.assert_has_calls(
            [
                call("useradd -m -G wheel -p 'password-hash' max"),
                call(
                    "mkdir -p /home/max/.cache /home/max/.config "
                    "/home/max/.local/share /home/max/.local/state"
                ),
                call(
                    "chown max:max /home/max /home/max/.cache "
                    "/home/max/.config /home/max/.local "
                    "/home/max/.local/share /home/max/.local/state"
                ),
            ]
        )

    def test_persisted_home_directories_belong_to_the_user(self) -> None:
        # A fresh install: /persist's directories were made by root before the
        # user existed, and KWallet's setup writes in one as the user.
        from util.testing import fake_build

        with fake_build() as build:
            mounts = [
                str(build.path("/home/max/.local/share/kwalletd")),
                str(build.path("/home/max/consume#play#digital#content#19851120 Windows")),
                str(build.path("/home/max/.cache/paru/clone")),
            ]
            with patch.object(setup_user, "mounts_under", return_value=mounts):
                setup_user.g_setup_user("max", "password-hash")
            self.assertIn("chown max:max /home/max/.local/share/kwalletd", build.chroot_commands)
            self.assertIn(
                "chown max:max '/home/max/consume#play#digital#content#19851120 Windows'",
                build.chroot_commands,
            )
            # The folders above a persisted one were made by root with it.
            self.assertIn("chown max:max /home/max/.cache/paru", build.chroot_commands)
            self.assertIn("chown max:max /home/max/.cache/paru/clone", build.chroot_commands)
            self.assertNotIn("chown max:max /home", build.chroot_commands)

    def test_generate_ssh_key_runs_as_target_user(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            commands: list[tuple[str, str]] = []

            def build_path(path: str) -> Path:
                return root / path.lstrip("/")

            def record_chroot(command: str) -> None:
                commands.append(("root", command))

            def record_chroot_user(command: str, username: str) -> None:
                commands.append((username, command))

            with patch.object(setup_user, "build_path", side_effect=build_path), \
                patch.object(setup_user, "chroot", side_effect=record_chroot), \
                patch.object(setup_user, "chroot_user", side_effect=record_chroot_user):
                setup_user._generate_ssh_key("max", "max@desktop")

            self.assertIn(("max", 'ssh-keygen -q -t ed25519 -N "" -C "max@desktop" -f /home/max/.ssh/id_ed25519'), commands)
            self.assertIn(("root", "chown max:max /home/max/.ssh"), commands)

    def test_generate_ssh_key_preserves_existing_private_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            private_key = root / "home/max/.ssh/id_ed25519"
            private_key.parent.mkdir(parents=True)
            private_key.write_text("existing key")

            with patch.object(
                setup_user,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ), patch.object(setup_user, "chroot") as chroot, patch.object(
                setup_user, "chroot_user"
            ) as chroot_user:
                setup_user._generate_ssh_key("max", "max@desktop")

            chroot.assert_not_called()
            chroot_user.assert_not_called()


if __name__ == "__main__":
    unittest.main()

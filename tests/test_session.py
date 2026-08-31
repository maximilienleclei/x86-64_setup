import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


plasma_settings = importlib.import_module("step.oe_configure_plasma_settings")
sddm = importlib.import_module("step.oa_configure_sddm")


class SessionSystemConfigurationTests(unittest.TestCase):
    def test_disables_idle_screen_locking(self) -> None:
        with patch.object(plasma_settings, "chroot") as chroot:
            plasma_settings._disable_idle_screen_lock("max")

        self.assertEqual(
            [call.args[0] for call in chroot.call_args_list],
            [
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key Autolock false",
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key LockOnResume false",
            ],
        )

    def test_configures_sddm_autologin_with_session_filename(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                sddm,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                sddm._setup_sddm_autologin(
                    "max", "/usr/share/wayland-sessions/plasma.desktop"
                )

            self.assertEqual(
                (build_root / "etc/sddm.conf.d/autologin.conf").read_text(),
                "[Autologin]\nUser=max\nSession=plasma.desktop\n",
            )

    def test_deck_uses_the_shared_plasma_session(self) -> None:
        project_root = Path(__file__).parents[1]
        with (project_root / "config/base.toml").open("rb") as stream:
            base_config = tomllib.load(stream)
        with (project_root / "config/host/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertEqual(
            deck_config.get("default_session", base_config["default_session"]),
            base_config["default_session"],
        )


if __name__ == "__main__":
    unittest.main()

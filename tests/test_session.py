import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


session = importlib.import_module("step.o_configure_session")


class SessionConfigurationTests(unittest.TestCase):
    def test_disables_idle_screen_locking(self) -> None:
        with patch.object(session, "chroot") as chroot:
            session._disable_idle_screen_lock("max")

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
                session,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                session._setup_sddm_autologin(
                    "max", "/usr/share/wayland-sessions/plasma.desktop"
                )

            self.assertEqual(
                (build_root / "etc/sddm.conf.d/autologin.conf").read_text(),
                "[Autologin]\nUser=max\nSession=plasma.desktop\n",
            )


if __name__ == "__main__":
    unittest.main()

import importlib
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


dropbox = importlib.import_module("step.nd_setup_dropbox")


class DropboxSetupPathTests(unittest.TestCase):
    def test_dropbox_startup_keeps_home_and_startup_links_out_of_user_home(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            legacy_global_wants_path = (
                root / "etc/systemd/user/default.target.wants/dropbox.service"
            )
            legacy_global_wants_path.parent.mkdir(parents=True)
            legacy_global_wants_path.symlink_to("../dropbox.service")
            autostart_path = home / ".config/autostart/dropbox.desktop"
            autostart_path.parent.mkdir(parents=True)
            autostart_path.write_text("legacy")
            user_wants_path = (
                home / ".config/systemd/user/default.target.wants/dropbox.service"
            )
            user_wants_path.parent.mkdir(parents=True)
            user_wants_path.symlink_to("/usr/lib/systemd/user/dropbox.service")

            with (
                patch.object(dropbox, "user_home", return_value=home),
                patch.object(
                    dropbox,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
            ):
                dropbox._install_dropbox_wrapper("max")
                dropbox._install_dropbox_browser_wrapper("max")
                dropbox._setup_dropbox_autostart("max")

            wrapper = (root / "usr/local/bin/dropbox").read_text()
            self.assertIn('dropbox_home="/home/max/app/Dropbox"', wrapper)
            self.assertIn('dropbox_entry="$dropbox_home/.dropbox-dist/dropboxd"', wrapper)
            self.assertIn('dropbox_entry="/usr/bin/dropbox"', wrapper)
            self.assertIn("--dev /dev", wrapper)
            self.assertIn('--dev-bind "/dev/dri" "/dev/dri"', wrapper)
            self.assertIn('--tmpfs "/home/max"', wrapper)
            self.assertIn(
                '--symlink "$dropbox_home/.dropbox" "/home/max/.dropbox"',
                wrapper,
            )
            self.assertIn(
                "--setenv XDG_CURRENT_DESKTOP X-Generic",
                wrapper,
            )
            self.assertIn('exec bwrap "${bwrap_args[@]}"', wrapper)

            service = (root / "etc/systemd/user/dropbox.service").read_text()
            self.assertIn("Environment=HOME=/home/max/app/Dropbox", service)
            self.assertIn(
                "Environment=XDG_CONFIG_HOME=/home/max/app/Dropbox/.config", service
            )
            self.assertIn(
                "Environment=XDG_CACHE_HOME=/home/max/app/Dropbox/.cache", service
            )
            self.assertIn("Environment=XDG_CURRENT_DESKTOP=X-Generic", service)
            self.assertIn("After=graphical-session.target", service)
            self.assertIn("PartOf=graphical-session.target", service)
            self.assertIn("ExecStart=/usr/local/bin/dropbox", service)
            self.assertIn("KillMode=control-group", service)

            global_wants_path = (
                root
                / "etc/systemd/user/graphical-session.target.wants/dropbox.service"
            )
            self.assertEqual(os.readlink(global_wants_path), "../dropbox.service")
            self.assertFalse(legacy_global_wants_path.exists())
            self.assertFalse(legacy_global_wants_path.is_symlink())
            self.assertFalse(autostart_path.exists())
            self.assertFalse(user_wants_path.exists())
            self.assertFalse(user_wants_path.is_symlink())

            browser_wrapper = (
                root / "usr/local/bin/arch-setup-dropbox-browser"
            ).read_text()
            self.assertIn('export HOME="/home/max"', browser_wrapper)
            self.assertIn('exec /usr/local/bin/brave "$@"', browser_wrapper)

            browser_desktop = (
                home / "app/Dropbox/.local/share/applications/dropbox-brave.desktop"
            ).read_text()
            self.assertIn(
                "Exec=/usr/local/bin/arch-setup-dropbox-browser %U", browser_desktop
            )
            mimeapps = (home / "app/Dropbox/.config/mimeapps.list").read_text()
            self.assertIn(
                "x-scheme-handler/https=dropbox-brave.desktop", mimeapps
            )


if __name__ == "__main__":
    unittest.main()

import importlib
import os
import unittest

from util.testing import fake_build


dropbox = importlib.import_module("step.nd_setup_dropbox")
wrappers = importlib.import_module("step.na_setup_app_wrappers")


class DropboxSetupPathTests(unittest.TestCase):
    def test_dropbox_startup_keeps_home_and_startup_links_out_of_user_home(self) -> None:
        with fake_build() as build:
            root = build.root
            home = build.home("max")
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

            wrappers.install_app_wrappers()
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
                root / "usr/local/bin/x86-64-setup-dropbox-browser"
            ).read_text()
            self.assertIn('export HOME="/home/max"', browser_wrapper)
            self.assertIn('exec /usr/local/bin/brave "$@"', browser_wrapper)

            browser_desktop = (
                home / "app/Dropbox/.local/share/applications/dropbox-brave.desktop"
            ).read_text()
            self.assertIn(
                "Exec=/usr/local/bin/x86-64-setup-dropbox-browser %U", browser_desktop
            )
            mimeapps = (home / "app/Dropbox/.config/mimeapps.list").read_text()
            self.assertIn(
                "x-scheme-handler/https=dropbox-brave.desktop", mimeapps
            )


class DropboxExcludeAllTests(unittest.TestCase):
    def test_installs_script_and_enabled_user_unit(self) -> None:
        with fake_build() as build:
            dropbox.setup_dropbox_exclude_all()
            root = build.root
            script = root / "usr/local/bin/x86-64-setup-dropbox-exclude-all"
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertIn("ignore_set_add", script.read_text())
            unit = "x86-64-setup-dropbox-exclude-all.service"
            self.assertIn(
                "ExecStart=/usr/local/bin/x86-64-setup-dropbox-exclude-all",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            self.assertTrue(
                (
                    root / "etc/systemd/user/graphical-session.target.wants" / unit
                ).is_symlink()
            )


if __name__ == "__main__":
    unittest.main()

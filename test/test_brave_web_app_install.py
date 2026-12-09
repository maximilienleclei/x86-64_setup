import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


brave_web_apps = importlib.import_module("util.brave_web_apps")
setup_apps = importlib.import_module("build.nc_setup_brave")


class BraveWebAppInstallTests(unittest.TestCase):
    def test_install_writes_entries_and_icons_and_removes_stale_managed_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            applications_dir = home / ".local/share/applications"
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_theme_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_THEME_DIR
            applications_dir.mkdir(parents=True)
            icon_dir.mkdir(parents=True)
            icon_theme_dir.mkdir(parents=True)
            (applications_dir / "x86-64-setup-brave-old.desktop").write_text("old\n")
            (applications_dir / "brave-old.example__-Default.desktop").write_text(
                "[Desktop Entry]\n"
                "Icon=old\n"
                "X-Arch-Setup-Brave-WebApp=old\n"
            )
            (icon_dir / "old.png").write_bytes(b"old")
            (icon_theme_dir / "x86-64-setup-brave-old.png").write_bytes(b"old")

            def download_icon(app, icon_path):
                icon_path.write_bytes(f"icon:{app.app_id}".encode())
                return True

            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(
                    setup_apps,
                    "_download_brave_web_app_icon",
                    side_effect=download_icon,
                ),
            ):
                setup_apps.install_brave_web_apps("max", "desktop")

            self.assertFalse((applications_dir / "x86-64-setup-brave-old.desktop").exists())
            self.assertFalse(
                (applications_dir / "brave-old.example__-Default.desktop").exists()
            )
            self.assertFalse((icon_dir / "old.png").exists())
            self.assertFalse((icon_theme_dir / "x86-64-setup-brave-old.png").exists())

            for app in brave_web_apps.BRAVE_WEB_APPS:
                desktop_path = applications_dir / brave_web_apps.desktop_filename(app)
                wayland_desktop_path = (
                    applications_dir / brave_web_apps.wayland_desktop_filename(app)
                )
                icon_path = icon_dir / brave_web_apps.icon_filename(app)
                icon_theme_path = icon_theme_dir / brave_web_apps.icon_theme_filename(app)
                desktop = desktop_path.read_text()
                wayland_desktop = wayland_desktop_path.read_text()

                self.assertTrue(desktop_path.is_file())
                self.assertTrue(wayland_desktop_path.is_file())
                self.assertTrue(icon_path.is_file())
                self.assertTrue(icon_theme_path.is_file())
                self.assertEqual(icon_theme_path.read_bytes(), icon_path.read_bytes())
                self.assertIn(f"Name={app.name} (Web)", desktop)
                self.assertIn(f"Comment={app.description}", desktop)
                self.assertIn(
                    f"Icon={brave_web_apps.icon_theme_name(app)}",
                    desktop,
                )
                self.assertNotIn("--class=", desktop)
                self.assertIn(
                    f"StartupWMClass={brave_web_apps.wayland_app_id(app)}",
                    desktop,
                )
                if app.start_menu:
                    self.assertNotIn("NoDisplay=true", desktop)
                else:
                    self.assertIn("NoDisplay=true", desktop)
                self.assertIn(
                    f"Icon={brave_web_apps.icon_theme_name(app)}",
                    wayland_desktop,
                )
                self.assertIn("NoDisplay=true", wayland_desktop)

    def test_slack_workspaces_reuse_a_cached_icon_even_when_it_is_last(self) -> None:
        apps = tuple(
            next(app for app in brave_web_apps.BRAVE_WEB_APPS if app.app_id == app_id)
            for app_id in ("mila", "neuromod", "simexp")
        )
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_dir.mkdir(parents=True)
            (icon_dir / brave_web_apps.icon_filename(apps[-1])).write_bytes(b"slack icon")
            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(setup_apps, "BRAVE_WEB_APPS", apps),
                patch.object(setup_apps, "_download_brave_web_app_icon") as download,
            ):
                setup_apps.install_brave_web_apps("max", "desktop")
            download.assert_not_called()
            for app in apps:
                self.assertEqual(
                    (icon_dir / brave_web_apps.icon_filename(app)).read_bytes(), b"slack icon"
                )
                for filename in (
                    brave_web_apps.desktop_filename(app),
                    brave_web_apps.wayland_desktop_filename(app),
                ):
                    self.assertIn(
                        f"Icon={brave_web_apps.icon_theme_name(app)}\n",
                        (home / ".local/share/applications" / filename).read_text(),
                    )

    def test_shared_product_icon_is_downloaded_only_once(self) -> None:
        apps = tuple(app for app in brave_web_apps.BRAVE_WEB_APPS
                     if app.app_id in {"simexp", "mila", "neuromod"})
        with tempfile.TemporaryDirectory() as temporary:
            def download_icon(app, path):
                path.write_bytes(b"slack icon")
                return True

            with (
                patch.object(setup_apps, "user_home", return_value=Path(temporary)),
                patch.object(setup_apps, "BRAVE_WEB_APPS", apps),
                patch.object(setup_apps, "_download_brave_web_app_icon",
                             side_effect=download_icon) as download,
            ):
                setup_apps.install_brave_web_apps("max", "desktop")
            self.assertEqual(download.call_count, 1)
            for app in apps:
                self.assertEqual(
                    (Path(temporary) / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
                     / brave_web_apps.icon_filename(app)).read_bytes(), b"slack icon"
                )

    def test_existing_icons_are_kept_without_refreshing_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_dir.mkdir(parents=True)
            icon_theme_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_THEME_DIR
            app = brave_web_apps.BRAVE_WEB_APPS[0]
            icon_path = icon_dir / brave_web_apps.icon_filename(app)
            frozen_icon = b"frozen icon"
            icon_path.write_bytes(frozen_icon)

            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(setup_apps, "BRAVE_WEB_APPS", (app,)),
                patch.object(
                    setup_apps,
                    "_download_brave_web_app_icon",
                ) as download_icon,
            ):
                setup_apps.install_brave_web_apps("max", "desktop")

            self.assertEqual(icon_path.read_bytes(), frozen_icon)
            self.assertEqual(
                (icon_theme_dir / brave_web_apps.icon_theme_filename(app)).read_bytes(),
                frozen_icon,
            )
            download_icon.assert_not_called()

    def test_new_product_icon_revision_replaces_the_old_cached_favicon(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_theme_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_THEME_DIR
            icon_dir.mkdir(parents=True)
            icon_theme_dir.mkdir(parents=True)
            app = next(
                app for app in brave_web_apps.BRAVE_WEB_APPS if app.app_id == "bmo"
            )
            old_icon_path = icon_dir / "bmo.png"
            old_theme_path = icon_theme_dir / "x86-64-setup-brave-bmo.png"
            old_icon_path.write_bytes(b"old favicon")
            old_theme_path.write_bytes(b"old favicon")

            def download_icon(downloaded_app, icon_path):
                self.assertIs(downloaded_app, app)
                self.assertEqual(icon_path.name, "bmo-v2.png")
                icon_path.write_bytes(b"product icon")
                return True

            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(setup_apps, "BRAVE_WEB_APPS", (app,)),
                patch.object(
                    setup_apps,
                    "_download_brave_web_app_icon",
                    side_effect=download_icon,
                ),
            ):
                setup_apps.install_brave_web_apps("max", "desktop")

            self.assertFalse(old_icon_path.exists())
            self.assertEqual(
                (icon_dir / "bmo-v2.png").read_bytes(), b"product icon"
            )
            self.assertEqual(
                old_theme_path.read_bytes(),
                b"product icon",
            )

    def test_install_keeps_a_launcher_icon_when_favicon_downloads_fail(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"

            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(
                    setup_apps,
                    "_download_brave_web_app_icon",
                    return_value=False,
                ),
            ):
                setup_apps.install_brave_web_apps("max", "desktop")

            applications_dir = home / ".local/share/applications"
            for app in brave_web_apps.BRAVE_WEB_APPS:
                desktop = (
                    applications_dir / brave_web_apps.desktop_filename(app)
                ).read_text()
                self.assertIn("Icon=brave-desktop", desktop)

    def test_rebuilds_kde_service_cache_with_configured_locale(self) -> None:
        with patch.object(setup_apps, "chroot_user") as chroot_user:
            setup_apps.rebuild_kde_service_cache("max")

        chroot_user.assert_called_once_with(
            "env LANG=en_CA.UTF-8 LC_ALL=en_CA.UTF-8 kbuildsycoca6 --noincremental",
            "max",
        )

    def test_desktop_only_web_apps_are_not_installed_on_other_hosts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            applications_dir = home / ".local/share/applications"
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_theme_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_THEME_DIR
            applications_dir.mkdir(parents=True)
            icon_dir.mkdir(parents=True)
            icon_theme_dir.mkdir(parents=True)

            jellyfin = next(
                app
                for app in brave_web_apps.BRAVE_WEB_APPS
                if app.app_id == "jellyfin"
            )
            (applications_dir / brave_web_apps.desktop_filename(jellyfin)).write_text(
                "old\n"
            )
            (
                applications_dir / brave_web_apps.wayland_desktop_filename(jellyfin)
            ).write_text(
                "old\nX-Arch-Setup-Brave-WebApp=jellyfin\n"
            )
            (icon_dir / brave_web_apps.icon_filename(jellyfin)).write_bytes(b"old")
            (icon_theme_dir / brave_web_apps.icon_theme_filename(jellyfin)).write_bytes(
                b"old"
            )

            def download_icon(app, icon_path):
                icon_path.write_bytes(f"icon:{app.app_id}".encode())
                return True

            with (
                patch.object(setup_apps, "user_home", return_value=home),
                patch.object(
                    setup_apps,
                    "_download_brave_web_app_icon",
                    side_effect=download_icon,
                ),
            ):
                setup_apps.install_brave_web_apps("max", "deck")

            self.assertFalse(
                (applications_dir / brave_web_apps.desktop_filename(jellyfin)).exists()
            )
            self.assertFalse(
                (
                    applications_dir
                    / brave_web_apps.wayland_desktop_filename(jellyfin)
                ).exists()
            )
            self.assertFalse(
                (icon_dir / brave_web_apps.icon_filename(jellyfin)).exists()
            )
            self.assertFalse(
                (icon_theme_dir / brave_web_apps.icon_theme_filename(jellyfin)).exists()
            )


if __name__ == "__main__":
    unittest.main()

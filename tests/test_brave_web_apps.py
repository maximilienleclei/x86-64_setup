import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


brave_web_apps = importlib.import_module("util.brave_web_apps")
setup_apps = importlib.import_module("step.nc_setup_brave")


class BraveWebAppTests(unittest.TestCase):
    def test_catalog_contains_requested_apps_with_descriptions(self) -> None:
        expected_ids = {
            "google-maps",
            "proton-mail",
            "proton-calendar",
            "amazon",
            "proton-drive",
            "youtube",
            "microsoft-teams",
            "instagram",
            "facebook",
            "x",
            "bluesky",
            "threads",
            "discord",
            "tiktok",
            "linkedin",
            "reddit",
            "dropbox",
            "tailscale",
            "chatgpt",
            "ground-news",
            "google-meet",
            "google-docs",
            "google-slides",
            "google-sheets",
            "bmo",
            "centre-etudiant",
            "rbc",
            "steam",
            "whatsapp",
            "wise",
            "proton-meet",
            "weather",
            "jellyfin",
            "simexp",
            "neuromod",
            "mila",
        }

        apps = brave_web_apps.BRAVE_WEB_APPS
        self.assertEqual({app.app_id for app in apps}, expected_ids)
        self.assertEqual(len(apps), len(expected_ids))
        self.assertEqual(len({app.url for app in apps}), len(apps))

        for app in apps:
            self.assertTrue(app.name)
            self.assertTrue(app.description)
            self.assertTrue(app.url.startswith(("http://", "https://")))

    def test_wayland_app_ids_follow_brave_app_window_names(self) -> None:
        apps = {app.app_id: app for app in brave_web_apps.BRAVE_WEB_APPS}

        self.assertEqual(
            brave_web_apps.wayland_app_id(apps["reddit"]),
            "brave-www.reddit.com__-Default",
        )
        self.assertEqual(
            brave_web_apps.wayland_app_id(apps["google-maps"]),
            "brave-maps.google.com__-Default",
        )
        self.assertEqual(
            brave_web_apps.wayland_app_id(apps["centre-etudiant"]),
            "brave-academique-dmz.synchro.umontreal.ca__psp_acprpr9_-Default",
        )

    def test_affected_apps_use_product_icons_and_a_new_cache_revision(self) -> None:
        expected_sources = {
            "proton-mail": "mail.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-calendar": "calendar.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-drive": "drive.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-meet": "meet.proton.me/assets/apple-touch-icon-1024x1024.png",
            "google-meet": "productlogos/meet_2026/v2/web-512dp/",
            "google-docs": "productlogos/docs_2026/v2/web-512dp/",
            "google-slides": "productlogos/slides_2026/v2/web-512dp/",
            "google-sheets": "productlogos/sheets_2026q3/v1/web-512dp/",
            "bmo": "bmo.com/banking/digital/assets/favicon/favicon-196x196.png",
            "rbc": "play-lh.googleusercontent.com/eXROcu_vQR_c513JZxgxeIBBa9vRr1cXEjWGFGc1E0ovFHCYU2m1kG2jPo48Nk7ZnU7S2Rlm1onYOb71kktq6A=s0",
            "whatsapp": "play-lh.googleusercontent.com/Gqxk4T0uZsDwFp07DE-508hkyvcNmgFuRwPiwTEfF7D7OzGv1FdHDzEyMxNsSBZLOJlGpe3ULvVM2RgrRAlBqA=s0",
        }
        apps = {app.app_id: app for app in brave_web_apps.BRAVE_WEB_APPS}

        for app_id, source in expected_sources.items():
            app = apps[app_id]
            self.assertIsNotNone(app.icon_url)
            self.assertIn(source, app.icon_url)
            self.assertEqual(app.icon_revision, 2)
            self.assertEqual(
                brave_web_apps.icon_filename(app), f"{app_id}-v2.png"
            )
            self.assertEqual(brave_web_apps.web_app_icon_url(app), app.icon_url)

    def test_desktop_entries_use_brave_app_mode_and_configured_metadata(self) -> None:
        for app in brave_web_apps.BRAVE_WEB_APPS:
            icon = brave_web_apps.icon_theme_name(app)
            desktop = brave_web_apps.desktop_entry(app, icon)

            self.assertIn(f"Name={app.name} (Web)", desktop)
            self.assertIn(f"Comment={app.description}", desktop)
            self.assertIn(
                f'Exec=/usr/local/bin/brave "--app={app.url}"',
                desktop,
            )
            self.assertNotIn("--class=", desktop)
            self.assertIn(f"Icon={icon}", desktop)
            self.assertIn(
                f"StartupWMClass={brave_web_apps.wayland_app_id(app)}",
                desktop,
            )
            self.assertIn("Categories=Network;WebBrowser;", desktop)

    def test_install_writes_entries_and_icons_and_removes_stale_managed_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            applications_dir = home / ".local/share/applications"
            icon_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_DIR
            icon_theme_dir = home / brave_web_apps.BRAVE_WEB_APP_ICON_THEME_DIR
            applications_dir.mkdir(parents=True)
            icon_dir.mkdir(parents=True)
            icon_theme_dir.mkdir(parents=True)
            (applications_dir / "arch-setup-brave-old.desktop").write_text("old\n")
            (icon_dir / "old.png").write_bytes(b"old")
            (icon_theme_dir / "arch-setup-brave-old.png").write_bytes(b"old")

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
                setup_apps._install_brave_web_apps("max", "desktop")

            self.assertFalse((applications_dir / "arch-setup-brave-old.desktop").exists())
            self.assertFalse((icon_dir / "old.png").exists())
            self.assertFalse((icon_theme_dir / "arch-setup-brave-old.png").exists())

            for app in brave_web_apps.BRAVE_WEB_APPS:
                desktop_path = applications_dir / brave_web_apps.desktop_filename(app)
                icon_path = icon_dir / brave_web_apps.icon_filename(app)
                icon_theme_path = icon_theme_dir / brave_web_apps.icon_theme_filename(app)
                desktop = desktop_path.read_text()

                self.assertTrue(desktop_path.is_file())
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
                setup_apps._install_brave_web_apps("max", "desktop")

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
            old_theme_path = icon_theme_dir / "arch-setup-brave-bmo.png"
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
                setup_apps._install_brave_web_apps("max", "desktop")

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
                setup_apps._install_brave_web_apps("max", "desktop")

            applications_dir = home / ".local/share/applications"
            for app in brave_web_apps.BRAVE_WEB_APPS:
                desktop = (
                    applications_dir / brave_web_apps.desktop_filename(app)
                ).read_text()
                self.assertIn("Icon=brave-desktop", desktop)

    def test_rebuilds_kde_service_cache_with_configured_locale(self) -> None:
        with patch.object(setup_apps, "chroot_user") as chroot_user:
            setup_apps._rebuild_kde_service_cache("max")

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
                setup_apps._install_brave_web_apps("max", "deck")

            self.assertFalse(
                (applications_dir / brave_web_apps.desktop_filename(jellyfin)).exists()
            )
            self.assertFalse(
                (icon_dir / brave_web_apps.icon_filename(jellyfin)).exists()
            )
            self.assertFalse(
                (icon_theme_dir / brave_web_apps.icon_theme_filename(jellyfin)).exists()
            )


if __name__ == "__main__":
    unittest.main()

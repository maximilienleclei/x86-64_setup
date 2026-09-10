import importlib
import unittest


brave_web_apps = importlib.import_module("util.brave_web_apps")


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
            "proton-docs",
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
        self.assertEqual(
            brave_web_apps.wayland_desktop_filename(apps["reddit"]),
            "brave-www.reddit.com__-Default.desktop",
        )

    def test_affected_apps_use_product_icons_and_a_new_cache_revision(self) -> None:
        expected_sources = {
            "proton-mail": "mail.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-calendar": "calendar.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-drive": "drive.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-meet": "meet.proton.me/assets/apple-touch-icon-1024x1024.png",
            "proton-docs": "docs.proton.me/assets/apple-touch-icon-1024x1024.png",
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
            desktop = brave_web_apps.desktop_entry(
                app,
                icon,
                no_display=not app.start_menu,
            )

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
            if app.start_menu:
                self.assertNotIn("NoDisplay=true", desktop)
            else:
                self.assertIn("NoDisplay=true", desktop)

            window_desktop = brave_web_apps.wayland_desktop_entry(app, icon)
            self.assertIn(f"Icon={icon}", window_desktop)
            self.assertIn("NoDisplay=true", window_desktop)
            self.assertIn(
                f"X-Arch-Setup-Brave-WebApp={app.app_id}",
                window_desktop,
            )

    def test_google_maps_stays_a_web_app_but_not_in_the_start_menu(self) -> None:
        apps = {app.app_id: app for app in brave_web_apps.BRAVE_WEB_APPS}

        google_maps = apps["google-maps"]
        self.assertFalse(google_maps.start_menu)
        self.assertEqual(google_maps.url, "https://maps.google.com/")

        proton_docs = apps["proton-docs"]
        self.assertTrue(proton_docs.start_menu)
        self.assertEqual(
            proton_docs.url,
            "https://docs.proton.me/u/1/recents",
        )


if __name__ == "__main__":
    unittest.main()

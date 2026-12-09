import importlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


setup_apps = importlib.import_module("step.nc_setup_brave")


class BraveSettingsTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_profile_defaults_match_requested_brave_ui(self) -> None:
        defaults = json.loads(
            (self.project_root / "config/app/Brave/brave_preferences.json").read_text()
        )

        self.assertEqual(defaults["brave.sidebar.sidebar_show_option"], 3)
        self.assertEqual(defaults["brave.new_tab_page.shows_options"], 0)
        self.assertTrue(defaults["brave.new_tab_page.show_background_image"])
        self.assertEqual(
            defaults["brave.new_tab_page.background"],
            {"type": "brave", "random": True, "selected_value": ""},
        )

        hidden_widgets = (
            "show_clock",
            "show_stats",
            "show_rewards",
            "show_brave_news",
            "show_together",
            "show_brave_vpn",
        )
        for widget in hidden_widgets:
            self.assertFalse(defaults[f"brave.new_tab_page.{widget}"])

        self.assertFalse(defaults["brave.brave_search.show-ntp-search"])
        self.assertFalse(defaults["brave.brave_search.show-ntp-chat"])
        self.assertFalse(defaults["ntp.shortcust_visible"])
        self.assertFalse(defaults["ntp.custom_links_visible"])

    def test_install_merges_profile_defaults_without_discarding_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            preferences_path = (
                home
                / "app/Brave/.config/BraveSoftware/Brave-Browser/Default/Preferences"
            )
            preferences_path.parent.mkdir(parents=True)
            preferences_path.write_text(
                json.dumps(
                    {
                        "browser": {"custom_setting": True},
                        "brave": {"sidebar": {"keep_me": "yes"}},
                    }
                )
            )

            with patch.object(setup_apps, "user_home", return_value=home):
                setup_apps.install_brave_profile_preferences("max")

            preferences = json.loads(preferences_path.read_text())
            self.assertTrue(preferences["browser"]["custom_setting"])
            self.assertEqual(preferences["brave"]["sidebar"]["keep_me"], "yes")
            self.assertEqual(preferences["brave"]["sidebar"]["sidebar_show_option"], 3)
            self.assertFalse(preferences["brave"]["brave_search"]["show-ntp-search"])
            self.assertFalse(preferences["ntp"]["shortcust_visible"])

    def test_brave_remains_the_default_desktop_browser(self) -> None:
        mimeapps = (
            self.project_root / "config/home/all/.config/mimeapps.list"
        ).read_text()

        for association in (
            "text/html=Brave.desktop",
            "x-scheme-handler/http=Brave.desktop",
            "x-scheme-handler/https=Brave.desktop",
        ):
            self.assertIn(association, mimeapps)


if __name__ == "__main__":
    unittest.main()

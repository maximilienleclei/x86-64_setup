"""config/app/Brave/brave_policies.json: what every machine's Brave is held to."""

import json
import unittest
from pathlib import Path

POLICIES = json.loads((Path(__file__).parents[1] / "config/app/Brave/brave_policies.json").read_text())


class BravePolicyTests(unittest.TestCase):
    def test_brave_search_is_the_search_engine(self) -> None:
        self.assertTrue(POLICIES["DefaultSearchProviderEnabled"])
        self.assertTrue(POLICIES["DefaultSearchProviderSearchURL"].startswith("https://search.brave.com/search?q="))
        self.assertIn("{searchTerms}", POLICIES["DefaultSearchProviderSearchURL"])

    def test_no_password_manager_and_the_bookmarks_bar_always(self) -> None:
        self.assertIs(POLICIES["PasswordManagerEnabled"], False)
        self.assertIs(POLICIES["BookmarkBarEnabled"], True)


if __name__ == "__main__":
    unittest.main()

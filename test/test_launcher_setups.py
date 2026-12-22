import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]


class LauncherSetupTests(unittest.TestCase):
    def test_the_icon_extractors_of_the_launchers_setups_are_one(self) -> None:
        """A recipe sees only its own folder: each Windows launcher's setup package has a copy."""
        copies = sorted(ROOT.glob("config/app/*/package/*-setup/extract_icon.py"))
        self.assertGreaterEqual(len(copies), 2)
        self.assertEqual({copy.read_text() for copy in copies}, {copies[0].read_text()},
                         "these copies differ: " + ", ".join(str(c.relative_to(ROOT)) for c in copies))


if __name__ == "__main__":
    unittest.main()

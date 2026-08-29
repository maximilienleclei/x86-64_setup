import unittest
from pathlib import Path


class RetroArchDesktopTests(unittest.TestCase):
    def test_custom_entry_keeps_retroarch_metadata(self) -> None:
        project_root = Path(__file__).parents[1]
        desktop = (
            project_root / "home_file/all/.local/share/applications/RetroArch.desktop"
        ).read_text()

        self.assertIn("GenericName=Game emulator frontend", desktop)
        self.assertIn(
            "Comment=Unified frontend for many game console emulators, "
            "frameworks and media players",
            desktop,
        )
        self.assertIn("Icon=com.libretro.RetroArch", desktop)
        self.assertIn("Categories=Game;Emulator;", desktop)


if __name__ == "__main__":
    unittest.main()

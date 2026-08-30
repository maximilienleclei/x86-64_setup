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

    def test_other_custom_entries_keep_application_metadata(self) -> None:
        project_root = Path(__file__).parents[1]
        expected = {
            "Brave.desktop": (
                "GenericName=Web Browser",
                "Comment=Access the Internet",
            ),
            "Cemu.desktop": (
                "GenericName=Wii U Emulator",
                "Comment=Software to emulate Wii U games and applications on PC",
            ),
            "Nextcloud.desktop": (
                "GenericName=Folder Sync",
                "Comment=Nextcloud desktop synchronization client",
            ),
            "RPCS3.desktop": (
                "GenericName=PlayStation 3 Emulator",
                "Comment=An open-source PlayStation 3 emulator/debugger written in C++.",
            ),
            "Ryujinx.desktop": (
                "GenericName=Nintendo Switch Emulator",
                "Comment=A Nintendo Switch Emulator",
            ),
            "ShadPS4.desktop": ("Comment=Launcher for shadPS4 emulator",),
            "Steam.desktop": (
                "Comment=Application for managing and playing games on Steam",
            ),
            "VSCodium.desktop": (
                "GenericName=Text Editor",
                "Comment=Code Editing. Redefined.",
            ),
            "qBittorrent.desktop": (
                "GenericName=BitTorrent client",
                "Comment=Open the qBittorrent Web UI",
            ),
        }

        desktop_root = project_root / "home_file/all/.local/share/applications"
        for filename, fields in expected.items():
            desktop = (desktop_root / filename).read_text()
            for field in fields:
                self.assertIn(field, desktop, filename)

    def test_qbittorrent_launcher_uses_brave_app_mode(self) -> None:
        project_root = Path(__file__).parents[1]
        desktop = (
            project_root / "home_file/all/.local/share/applications/qBittorrent.desktop"
        ).read_text()

        self.assertIn(
            'Exec=/usr/local/bin/brave "--app=http://127.0.0.1:8080"',
            desktop,
        )
        self.assertIn("Name=qBittorrent (Web)", desktop)
        self.assertIn("StartupWMClass=brave-127.0.0.1__-Default", desktop)
        self.assertNotIn("StartupWMClass=brave-localhost__-Default", desktop)
        self.assertNotIn("Exec=xdg-open", desktop)


if __name__ == "__main__":
    unittest.main()

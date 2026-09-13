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
            "Ludusavi.desktop": (
                "Comment=Tool for backing up your PC video game save data.",
            ),
            "Nicotine+.desktop": (
                "GenericName=Soulseek file-sharing client",
                "Comment=Graphical client for the Soulseek peer-to-peer network",
            ),
        }

        desktop_root = project_root / "home_file/all/.local/share/applications"
        for filename, fields in expected.items():
            desktop = (desktop_root / filename).read_text()
            for field in fields:
                self.assertIn(field, desktop, filename)

    def test_qbittorrent_uses_the_package_desktop_entry(self) -> None:
        project_root = Path(__file__).parents[1]
        self.assertFalse(
            (
                project_root
                / "home_file/all/.local/share/applications/qBittorrent.desktop"
            ).exists()
        )

        desktop = (
            project_root
            / "home_file/all/.local/share/applications/"
            "org.qbittorrent.qBittorrent.desktop"
        ).read_text()
        self.assertIn("Exec=/usr/local/bin/arch-setup-qbittorrent %U", desktop)
        self.assertIn("Icon=qbittorrent", desktop)

        start_menu_restart = (
            project_root
            / "home_file/all/.config/systemd/user/"
            "app-org.qbittorrent.qBittorrent@.service.d/override.conf"
        ).read_text()
        self.assertIn("Restart=on-failure", start_menu_restart)
        self.assertIn("RestartSec=10s", start_menu_restart)
        self.assertIn("RestartForceExitStatus=SIGTERM", start_menu_restart)

        autostart = (
            project_root / "home_file/all/.config/autostart/qBittorrent.desktop"
        ).read_text()
        self.assertIn("Exec=/usr/local/bin/arch-setup-qbittorrent", autostart)
        self.assertIn("X-KDE-autostart-phase=2", autostart)


if __name__ == "__main__":
    unittest.main()

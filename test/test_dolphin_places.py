import base64
import importlib
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree


places = importlib.import_module("build.of_configure_dolphin_places")
partition = importlib.import_module("build.a_wipe_partition_format")


class DolphinPlacesTests(unittest.TestCase):
    def _render(self, show_nextcloud: bool, show_main_partition: bool) -> str:
        return places._render_dolphin_places(
            "max",
            show_nextcloud,
            show_main_partition,
            "/org/freedesktop/UDisks2/block_devices/nvme0n1p2",
            "luks-uuid",
            "/org/freedesktop/UDisks2/block_devices/dm_2d0",
            "root-uuid",
        )

    def test_desktop_places_order_and_device_visibility(self) -> None:
        content = self._render(show_nextcloud=True, show_main_partition=True)

        self.assertLess(
            content.index("<title>Nextcloud</title>"),
            content.index("<title>Trash</title>"),
        )
        self.assertNotIn("Dropbox", content)
        # Proton Drive's folders are the home's own (Home): no place of its own
        self.assertNotIn("<title>Proton Drive</title>", content)
        self.assertIn(
            '<bookmark href="file:///home/max/produce/artificial_sapience_research">', content
        )
        self.assertLess(
            content.index("<title>Trash</title>"),
            content.index("<title>Recent Files</title>"),
        )
        self.assertIn(
            '<bookmark href="trash:/">\n'
            "  <title>Trash</title>",
            content,
        )
        self.assertIn('<bookmark:icon name="user-trash"/>', content)
        self.assertIn('<bookmark:icon name="nextcloud-logo"/>', content)
        icons = Path(__file__).parents[1] / "config/home/.local/share/icons/hicolor/scalable/places"
        for icon in ("nextcloud-logo",):
            self.assertTrue((icons / f"{icon}.svg").is_file())
        for title in ("Desktop", "Documents", "Music", "Pictures", "Videos"):
            self.assertNotIn(f"<title>{title}</title>", content)
        self.assertNotIn("<title>NVMe_SSD_2000GB</title>", content)
        self.assertIn(
            "<UDI>/org/freedesktop/UDisks2/block_devices/nvme0n1p2</UDI>\n"
            "    <uuid>luks-uuid</uuid>\n"
            "    <isSystemItem>true</isSystemItem>\n"
            "    <IsHidden>false</IsHidden>",
            content,
        )
        self.assertIn(
            "<UDI>/org/freedesktop/UDisks2/block_devices/dm_2d0</UDI>\n"
            "    <uuid>root-uuid</uuid>\n"
            "    <isSystemItem>true</isSystemItem>\n"
            "    <IsHidden>true</IsHidden>",
            content,
        )
        self.assertIn("<withRecentlyUsed>true</withRecentlyUsed>", content)
        self.assertIn(
            "<GroupState-RecentlySaved-IsHidden>true</GroupState-RecentlySaved-IsHidden>",
            content,
        )

    def test_deck_omits_nextcloud_place_but_shows_named_main_partition(self) -> None:
        content = self._render(show_nextcloud=False, show_main_partition=True)

        self.assertNotIn("<title>Nextcloud</title>", content)
        self.assertNotIn("<title>Dropbox</title>", content)
        self.assertNotIn("<title>Proton Drive</title>", content)
        self.assertIn('<bookmark href="trash:/">', content)
        self.assertIn(
            "<UDI>/org/freedesktop/UDisks2/block_devices/nvme0n1p2</UDI>\n"
            "    <uuid>luks-uuid</uuid>\n"
            "    <isSystemItem>true</isSystemItem>\n"
            "    <IsHidden>false</IsHidden>",
            content,
        )

    def test_partition_name_template_uses_actual_disk_capacity(self) -> None:
        blockdev_result = SimpleNamespace(stdout="2000398934016\n")
        with patch.object(partition.subprocess, "run", return_value=blockdev_result):
            self.assertEqual(
                partition.resolve_main_partition_name(
                    "/dev/nvme0n1", "NVMe_SSD_{size_gb}GB"
                ),
                "NVMe_SSD_2000GB",
            )

    def test_udisks_udi_escapes_device_name(self) -> None:
        self.assertEqual(
            places._udisks_udi("/dev/dm-0"),
            "/org/freedesktop/UDisks2/block_devices/dm_2d0",
        )

    def test_host_profiles_keep_partition_name_and_nextcloud_host_specific(self) -> None:
        root = Path(__file__).parents[1]
        base = (root / "config/base.toml").read_text()
        desktop = (root / "config/host/desktop/desktop.toml").read_text()
        deck = (root / "config/host/deck/deck.toml").read_text()

        self.assertIn('main_partition_name = "NVMe_SSD_{size_gb}GB"', base)
        self.assertIn('main_partition_name = "NVMe_SSD_2000GB"', desktop)
        self.assertIn("dolphin_show_nextcloud = false", deck)

    def test_desktop_dolphin_state_keeps_places_panel_wide(self) -> None:
        state_path = (
            Path(__file__).parents[1]
            / "config/host/desktop/home/.local/state/dolphinstaterc"
        )
        state = state_path.read_text()
        encoded_state = next(
            line.split("=", 1)[1]
            for line in state.splitlines()
            if line.startswith("State=")
        )
        state_bytes = base64.b64decode(encoded_state)

        # QMainWindow stores the left dock area's width at this offset.
        places_width = struct.unpack(">i", state_bytes[17:21])[0]
        self.assertEqual(places_width, 220)
        self.assertNotIn("RestorePositionForNextInstance", state)

    def test_dolphin_icon_labels_use_huge_width_on_all_hosts(self) -> None:
        config_path = Path(__file__).parents[1] / "config/home/.config/dolphinrc"
        config = config_path.read_text()

        self.assertIn("[IconsMode]", config)
        self.assertIn("TextWidthIndex=3", config)

    def test_toolbar_leaves_out_view_settings_split_view_and_menu(self) -> None:
        home = Path(__file__).parents[1] / "config/home"
        gui = ElementTree.parse(
            home / ".local/share/kxmlgui5/dolphin/dolphinui.rc"
        ).getroot()
        names = {action.get("name") for action in gui.iter("Action")}

        self.assertIn("url_navigators", names)
        self.assertFalse(names & {"view_settings", "split_view", "hamburger_menu"})
        # Below Dolphin's own version, or KDE would not merge in the shipped menus.
        self.assertEqual(gui.get("version"), "1")
        # Dolphin adds the menu button back on a new home's first start.
        self.assertIn(
            "[KDE Action Restrictions]", (home / ".config/dolphinrc").read_text()
        )
        self.assertIn(
            "action/hamburger_menu=false", (home / ".config/dolphinrc").read_text()
        )
        # Without that button, it doesn't remember that the menu bar is hidden.
        self.assertIn(
            "MenuBar=Disabled", (home / ".config/dolphinrc").read_text()
        )


if __name__ == "__main__":
    unittest.main()

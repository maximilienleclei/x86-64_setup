import importlib
import unittest
from pathlib import Path


places = importlib.import_module("step.o_configure_session")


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
            content.index("<title>Dropbox</title>"),
        )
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

    def test_deck_omits_nextcloud_place_and_hides_main_partition(self) -> None:
        content = self._render(show_nextcloud=False, show_main_partition=False)

        self.assertNotIn("<title>Nextcloud</title>", content)
        self.assertIn("<title>Dropbox</title>", content)
        self.assertIn(
            "<UDI>/org/freedesktop/UDisks2/block_devices/nvme0n1p2</UDI>\n"
            "    <uuid>luks-uuid</uuid>\n"
            "    <isSystemItem>true</isSystemItem>\n"
            "    <IsHidden>true</IsHidden>",
            content,
        )

    def test_udisks_udi_escapes_device_name(self) -> None:
        self.assertEqual(
            places._udisks_udi("/dev/dm-0"),
            "/org/freedesktop/UDisks2/block_devices/dm_2d0",
        )

    def test_host_profiles_keep_partition_name_and_nextcloud_host_specific(self) -> None:
        root = Path(__file__).parents[1]
        desktop = (root / "config/host/desktop.toml").read_text()
        deck = (root / "config/host/deck.toml").read_text()

        self.assertIn('main_partition_name = "NVMe_SSD_2000GB"', desktop)
        self.assertIn("dolphin_show_nextcloud = false", deck)


if __name__ == "__main__":
    unittest.main()

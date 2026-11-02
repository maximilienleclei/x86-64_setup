import unittest

from config.loader import load_config


class EmulatorConfigTests(unittest.TestCase):
    def test_retroarch_assets_and_slang_shaders_install_on_every_host(self) -> None:
        expected = {"retroarch-assets-ozone", "libretro-shaders-slang"}

        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname):
                packages = set(load_config(hostname).packages.extra)
                self.assertTrue(expected <= packages)

    def test_lrps2_is_installed_on_full_hosts_only(self) -> None:
        for hostname in ("desktop", "legion"):
            with self.subTest(hostname=hostname):
                packages = load_config(hostname).packages.extra
                self.assertIn("libretro-lrps2-git", packages)

        for hostname in ("macbook", "deck"):
            with self.subTest(hostname=hostname):
                packages = load_config(hostname).packages.extra
                self.assertNotIn("libretro-lrps2-git", packages)

    def test_full_azahar_hosts_install_the_release_core(self) -> None:
        for hostname in ("desktop", "legion"):
            with self.subTest(hostname=hostname):
                packages = load_config(hostname).packages.extra
                self.assertIn("libretro-azahar", packages)
                self.assertNotIn("libretro-azahar-git", packages)
                self.assertNotIn("rust", packages)

        for hostname in ("macbook", "deck"):
            with self.subTest(hostname=hostname):
                self.assertNotIn(
                    "libretro-azahar",
                    load_config(hostname).packages.extra,
                )


if __name__ == "__main__":
    unittest.main()

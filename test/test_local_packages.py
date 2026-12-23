import tempfile
import unittest
from pathlib import Path

from util import local_package
from util.testing import fake_build


class LocalPackageTests(unittest.TestCase):
    def test_built_only_when_not_cached(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            recipe = Path(directory)
            (recipe / "PKGBUILD").write_text("pkgname=foo\npkgver=1.0\npkgrel=2\n")
            for cached in (False, True):
                with self.subTest(cached=cached), fake_build() as build:
                    archive = "/home/max/.cache/paru/clone/x86-64-setup-foo/k/foo-1.0-2-x86_64.pkg.tar.zst"
                    if cached:
                        build.path(archive).parent.mkdir(parents=True)
                        build.path(archive).write_text("package")
                    local_package.install_local_package("foo", "max", recipe, "k")
                    commands = "\n".join(map(str, build.commands))
                    self.assertEqual("makepkg" in commands, not cached)
                    self.assertIn(f"pacman -U --noconfirm {archive}", build.chroot_commands)

    def test_a_change_to_the_recipe_builds_it_again(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            recipe = Path(directory)
            (recipe / "PKGBUILD").write_text("pkgver=1.0\n")
            first = local_package.fingerprint({"recipe": recipe})
            self.assertEqual(local_package.fingerprint({"recipe": recipe}), first)
            (recipe / "PKGBUILD").write_text("pkgver=1.1\n")
            self.assertNotEqual(local_package.fingerprint({"recipe": recipe}), first)

    def test_version_with_a_comment_after_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            recipe = Path(directory)
            (recipe / "PKGBUILD").write_text("pkgver=5603998 # The driver's version\npkgrel=1\n")
            self.assertEqual(local_package.version(recipe), "5603998-1")

    def test_every_recipe_has_a_version(self) -> None:
        for name, recipe in local_package.RECIPES.items():
            if (recipe / "PKGBUILD").is_file():
                with self.subTest(name):
                    local_package.version(recipe)


if __name__ == "__main__":
    unittest.main()

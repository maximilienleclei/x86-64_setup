"""Package recipes sit next to what they are for, in a ``package/<name>/`` folder, and
the build finds each by its name (util/local_package.py)."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from util.local_package import RECIPES, _find_recipes

ROOT = Path(__file__).resolve().parents[1]


class RecipeTests(unittest.TestCase):
    def test_every_recipe_has_its_build_script(self) -> None:
        self.assertTrue(RECIPES)
        for name, folder in RECIPES.items():
            with self.subTest(package=name):
                self.assertEqual(folder.parent.name, "package")
                self.assertTrue((folder / "PKGBUILD").is_file() or (folder / "PKGBUILD.in").is_file())

    def test_every_recipe_builds_an_x86_64_package(self) -> None:
        """util/local_package.py installs <name>-<version>-x86_64.pkg.tar.zst: an "any" package was
        built and then not found (the Ankama Launcher's setup, 2026-12-22)."""
        import re
        for name, folder in RECIPES.items():
            script = folder / "PKGBUILD" if (folder / "PKGBUILD").is_file() else folder / "PKGBUILD.in"
            with self.subTest(package=name):
                arch = re.search(r"^arch=\((.*?)\)", script.read_text(), re.M)
                self.assertIsNotNone(arch)
                self.assertIn("x86_64", arch.group(1))

    def test_no_recipe_outside_a_package_folder(self) -> None:
        tracked = subprocess.run(["git", "ls-files", "config"], cwd=ROOT, capture_output=True, text=True,
                                 check=True).stdout.splitlines()
        scripts = [Path(path) for path in tracked if Path(path).name in ("PKGBUILD", "PKGBUILD.in")]
        self.assertTrue(scripts)
        for script in scripts:
            with self.subTest(script=str(script)):
                self.assertEqual(script.parent.parent.name, "package")
                self.assertEqual(RECIPES.get(script.parent.name), ROOT / script.parent)

    def test_a_name_found_twice_stops_the_build(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "app/Foo/package/foo").mkdir(parents=True)
            (root / "system/Bar/package/foo").mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, "Two recipes for foo"):
                _find_recipes(root)


if __name__ == "__main__":
    unittest.main()

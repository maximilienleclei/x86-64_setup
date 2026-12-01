import importlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.hosts import HOSTS
from config.loader import load_config
from util import local_package
from util.testing import fake_build

h_install_packages = importlib.import_module("step.h_install_packages")

_ROOT = Path(__file__).parents[1]
_SAMEBOY = "libretro-sameboy-upstream"


def _recipe_fields(name: str, *fields: str) -> list[str]:
    """The values of ``fields`` once bash has read package/<name>/PKGBUILD."""
    script = 'source "$1"; shift; for f in "$@"; do declare -n v="$f"; echo "${v[*]}"; done'
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(_ROOT / "package" / name / "PKGBUILD"), *fields],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.splitlines()


class LocalPackageTests(unittest.TestCase):
    def test_every_local_package_has_its_recipe(self) -> None:
        for name in h_install_packages._LOCAL_PACKAGES:
            with self.subTest(name=name):
                (pkgname,) = _recipe_fields(name, "pkgname")
                self.assertEqual(pkgname, name)

    def test_local_packages_are_built_not_installed_from_the_aur(self) -> None:
        with (
            fake_build(),
            patch.object(h_install_packages, "_paru_install") as paru,
            patch.object(h_install_packages, "install_local_package") as install,
            patch.object(h_install_packages, "_install_supported_protonvpn_stack"),
            patch.object(h_install_packages, "_install_qca_openssl_compatibility_package"),
            patch.object(h_install_packages, "_install_patched_packages"),
        ):
            h_install_packages.h_install_packages(["retroarch", _SAMEBOY], "max")
        paru.assert_called_once_with(["retroarch"], "max")
        recipe = _ROOT / "package" / _SAMEBOY
        install.assert_called_once_with(
            _SAMEBOY, "max", recipe, local_package.fingerprint({"recipe": recipe})
        )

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


class SameBoyTests(unittest.TestCase):
    def test_every_host_gets_sameboy_from_its_authors_repository(self) -> None:
        for host in HOSTS:
            with fake_build():
                packages = load_config(host).packages.extra
            with self.subTest(host=host):
                self.assertIn(_SAMEBOY, packages)
                self.assertNotIn("libretro-sameboy", packages)

    def test_recipe_is_pinned_to_one_commit_and_takes_arch_packages_place(self) -> None:
        pkgver, commit, source, provides, conflicts = _recipe_fields(
            _SAMEBOY, "pkgver", "_commit", "source", "provides", "conflicts"
        )
        self.assertRegex(pkgver, r"^\d+\.\d+\.\d+$")
        self.assertRegex(commit, r"^[0-9a-f]{40}$")
        self.assertEqual(source, f"SameBoy::git+https://github.com/LIJI32/SameBoy.git#commit={commit}")
        self.assertEqual(provides, "libretro-sameboy")
        self.assertEqual(conflicts, "libretro-sameboy")


if __name__ == "__main__":
    unittest.main()

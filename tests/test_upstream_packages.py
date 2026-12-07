import hashlib
import json
import subprocess
import tomllib
import unittest
from unittest.mock import patch

from config.hosts import HOSTS
from config.loader import load_config
from step import he_upstream_packages as upstream
from util.local_package import RECIPES
from util.testing import fake_build


def _release(tag: str = "v2.6") -> dict:
    return {
        "tag_name": tag,
        "prerelease": False,
        "draft": False,
        "assets": [
            {
                "id": 1,
                "name": f"cemu-{tag[1:]}-ubuntu-22.04-x64.zip",
                "size": 10,
                "digest": "sha256:" + "a" * 64,
                "browser_download_url": f"https://example.org/{tag}/cemu.zip",
            },
            {"id": 2, "name": "cemu-macos.dmg", "size": 10, "digest": None,
             "browser_download_url": "https://example.org/mac.dmg"},
        ],
    }


class RecipeTests(unittest.TestCase):
    def test_every_release_recipe_is_complete_and_installed_somewhere(self) -> None:
        listed = set()
        for host in HOSTS:
            listed.update(load_config(host).packages.extra)
        recipes = sorted(path.parent for path in RECIPES.glob("*/upstream.toml"))
        self.assertTrue(recipes)
        for recipe in recipes:
            with self.subTest(recipe=recipe.name):
                template = (recipe / "PKGBUILD.in").read_text()
                self.assertIn("pkgver=@PKGVER@", template)
                self.assertIn("\n@SOURCES@\n", template)
                self.assertIn(f"pkgname={recipe.name}\n", template)
                self.assertNotIn("SKIP", template)
                spec = tomllib.loads((recipe / "upstream.toml").read_text())
                self.assertTrue(spec["files"])
                self.assertIn(recipe.name, listed)

    def test_rendered_recipe_lists_every_file_with_its_checksum(self) -> None:
        with fake_build() as build:
            target = build.path("/var/tmp/steamcmd")
            upstream._render(RECIPES / "steamcmd", target, "20180105", {"steamcmd_linux.tar.gz": "b" * 64})
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; echo "$pkgver"; printf "%s\\n" "${source[@]}" "${sha256sums[@]}"',
                 "bash", str(target / "PKGBUILD")],
                check=True, capture_output=True, text=True,
            )
        lines = result.stdout.splitlines()
        wrapper = hashlib.sha256((RECIPES / "steamcmd/steamcmd").read_bytes()).hexdigest()
        self.assertEqual(lines, ["20180105", "steamcmd_linux.tar.gz", "steamcmd", "b" * 64, wrapper])


class ReleaseTests(unittest.TestCase):
    def test_latest_release_assets_and_tag_files(self) -> None:
        spec = tomllib.loads((RECIPES / "cemu/upstream.toml").read_text())
        with patch.object(upstream, "_json", return_value=_release()) as fetch:
            release = upstream._release(spec)
        fetch.assert_called_once_with("https://api.github.com/repos/cemu-project/Cemu/releases/latest")
        self.assertEqual(release.version, "2.6")
        self.assertEqual(release.sources["cemu.zip"].sha256, "a" * 64)
        self.assertEqual(
            release.sources["info.cemu.Cemu.png"].url,
            "https://raw.githubusercontent.com/cemu-project/Cemu/v2.6/dist/linux/info.cemu.Cemu.png",
        )

    def test_newest_pre_release_and_version_from_the_asset_name(self) -> None:
        releases = [
            {"tag_name": "stable", "prerelease": False, "draft": False, "assets": []},
            {"tag_name": "pre", "prerelease": True, "draft": False, "assets": [
                {"id": 3, "name": "launcher-linux-qt-2026-11-19-1c35b9b.zip", "size": 1,
                 "digest": None, "browser_download_url": "https://example.org/l.zip"},
            ]},
        ]
        spec = {"github": "o/r", "prerelease": True,
                "version": r"-qt-(?P<version>[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]+)\.zip$",
                "files": {"launcher.zip": {"asset": r"^launcher-linux-qt-.*\.zip$"}}}
        with patch.object(upstream, "_json", return_value=releases):
            release = upstream._release(spec)
        self.assertEqual(release.version, "2026.11.19.1c35b9b")
        self.assertIsNone(release.sources["launcher.zip"].sha256)

    def test_a_changed_asset_name_stops_the_build(self) -> None:
        spec = {"github": "o/r", "files": {"a.zip": {"asset": "^nothing$"}}}
        with patch.object(upstream, "_json", return_value=_release()):
            with self.assertRaises(LookupError):
                upstream._release(spec)


class InstallTests(unittest.TestCase):
    def _install(self, build, release, downloaded: list[str]) -> list:
        """Run the step for cemu; return install_local_package's calls."""
        installs = []

        def install(name, username, recipe, key):
            installs.append((name, key, (recipe / "PKGBUILD").read_text()))
            archive = build.path(f"/home/max/.cache/paru/clone/x86-64-setup-{name}/{key}")
            archive.mkdir(parents=True, exist_ok=True)
            version = upstream.re.search(r"^pkgver=(\S+)$", (recipe / "PKGBUILD").read_text(), upstream.re.M)[1]
            (archive / f"{name}-{version}-1-x86_64.pkg.tar.zst").write_text("package")

        def download(source, path):
            downloaded.append(source.url)
            path.write_text("file")
            return "c" * 64

        with (
            patch.object(upstream, "_release", side_effect=release),
            patch.object(upstream, "_download", side_effect=download),
            patch.object(upstream, "install_local_package", side_effect=install),
        ):
            upstream.install_upstream_package("cemu", "max")
        return installs

    def test_built_once_per_release_and_reused_offline(self) -> None:
        def release(version):
            return lambda spec: upstream.Release(
                version, {"cemu.zip": upstream.Source(f"https://example.org/{version}", None)},
                {"tag": version},
            )

        with fake_build() as build:
            downloaded = []
            first = self._install(build, release("2.6"), downloaded)
            self.assertEqual(downloaded, ["https://example.org/2.6"])
            self.assertIn("pkgver=2.6\n", first[0][2])
            self.assertIn("sha256sums=('" + "c" * 64, first[0][2])

            again = self._install(build, release("2.6"), downloaded)
            self.assertEqual(len(downloaded), 1)  # Not downloaded again
            self.assertEqual(again[0][1], first[0][1])

            offline = self._install(build, OSError("no network"), downloaded)
            self.assertEqual(offline[0][1], first[0][1])
            self.assertEqual(len(downloaded), 1)

            newer = self._install(build, release("2.7"), downloaded)
            self.assertEqual(downloaded[-1], "https://example.org/2.7")
            cache = build.path("/home/max/.cache/paru/clone/x86-64-setup-cemu")
            self.assertEqual([p.name for p in cache.iterdir() if p.is_dir()], [newer[0][1]])
            self.assertEqual(json.loads((cache / "upstream.json").read_text())["version"], "2.7")

    def test_the_cache_belongs_to_the_user_before_makepkg_builds_into_it(self) -> None:
        def release(spec):
            return upstream.Release("2.6", {"cemu.zip": upstream.Source("https://example.org/c", None)}, {})

        with fake_build() as build:
            calls = []
            with patch.object(upstream, "chroot", side_effect=lambda command: calls.append(command)):
                self._install(build, release, [])
        self.assertEqual(calls[0], "chown max:max /home/max/.cache/paru/clone/x86-64-setup-cemu")

    def test_no_release_and_nothing_built_before_stops_the_build(self) -> None:
        with fake_build() as build, self.assertRaises(RuntimeError):
            self._install(build, OSError("no network"), [])


if __name__ == "__main__":
    unittest.main()

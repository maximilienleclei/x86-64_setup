import hashlib
import json
import subprocess
import tomllib
import unittest
from unittest.mock import patch

from config.hosts import HOSTS
from config.loader import load_config
from build import he_upstream_packages as upstream
from util.local_package import RECIPES, recipe
from util.testing import fake_build


def _release(tag: str = "v0.30.0") -> dict:
    return {
        "tag_name": tag,
        "prerelease": False,
        "draft": False,
        "assets": [
            {
                "id": 1,
                "name": f"ludusavi-{tag}-linux.tar.gz",
                "size": 10,
                "digest": "sha256:" + "a" * 64,
                "browser_download_url": f"https://example.org/{tag}/ludusavi.tar.gz",
            },
            {"id": 2, "name": f"ludusavi-{tag}-legal.zip", "size": 10, "digest": "sha256:" + "d" * 64,
             "browser_download_url": f"https://example.org/{tag}/legal.zip"},
            {"id": 3, "name": f"ludusavi-{tag}-mac.tar.gz", "size": 10, "digest": None,
             "browser_download_url": "https://example.org/mac.tar.gz"},
        ],
    }


class _Response:
    """What ``_open`` returns: ``body`` read in chunks, a ``Content-Length`` of ``length``."""

    def __init__(self, body: bytes, length: int) -> None:
        self.headers = {"Content-Length": str(length)}
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_) -> None:
        pass

    def read(self, size: int) -> bytes:
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk


class RecipeTests(unittest.TestCase):
    def test_every_release_recipe_is_complete_and_installed_somewhere(self) -> None:
        listed = set()
        for host in HOSTS:
            listed.update(load_config(host).packages.extra)
        recipes = sorted(folder for folder in RECIPES.values() if (folder / "upstream.toml").is_file())
        self.assertTrue(recipes)
        for folder in recipes:
            with self.subTest(folder=folder.name):
                template = (folder / "PKGBUILD.in").read_text()
                self.assertIn("pkgver=@PKGVER@", template)
                self.assertIn("\n@SOURCES@\n", template)
                self.assertIn(f"pkgname={folder.name}\n", template)
                self.assertNotIn("SKIP", template)
                spec = tomllib.loads((folder / "upstream.toml").read_text())
                self.assertTrue(spec["files"])
                self.assertIn(folder.name, listed)

    def test_rendered_recipe_lists_every_file_with_its_checksum(self) -> None:
        with fake_build() as build:
            target = build.path("/var/tmp/steamcmd")
            upstream._render(recipe("steamcmd"), target, "20180105", {"steamcmd_linux.tar.gz": "b" * 64})
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; echo "$pkgver"; printf "%s\\n" "${source[@]}" "${sha256sums[@]}"',
                 "bash", str(target / "PKGBUILD")],
                check=True, capture_output=True, text=True,
            )
        lines = result.stdout.splitlines()
        wrapper = hashlib.sha256((recipe("steamcmd") / "steamcmd").read_bytes()).hexdigest()
        self.assertEqual(lines, ["20180105", "steamcmd_linux.tar.gz", "steamcmd", "b" * 64, wrapper])


class ReleaseTests(unittest.TestCase):
    def test_latest_release_assets_and_tag_files(self) -> None:
        spec = tomllib.loads((recipe("ludusavi") / "upstream.toml").read_text())
        with patch.object(upstream, "_json", return_value=_release()) as fetch:
            release = upstream._release(spec)
        fetch.assert_called_once_with("https://api.github.com/repos/mtkennerly/ludusavi/releases/latest")
        self.assertEqual(release.version, "0.30.0")
        self.assertEqual(release.sources["ludusavi.tar.gz"].sha256, "a" * 64)
        self.assertEqual(
            release.sources["icon.png"].url,
            "https://raw.githubusercontent.com/mtkennerly/ludusavi/v0.30.0/assets/icon.png",
        )

    def test_newest_pre_release_and_version_from_the_asset_name(self) -> None:
        releases = [
            {"tag_name": "stable", "prerelease": False, "draft": False, "assets": []},
            {"tag_name": "pre", "prerelease": True, "draft": False, "assets": [
                {"id": 3, "name": "shadPS4QtLauncher-linux-qt-2026-11-19-1c35b9b.zip", "size": 1,
                 "digest": None, "browser_download_url": "https://example.org/l.zip"},
            ]},
        ]
        spec = {"github": "o/launcher", "prerelease": True,
                "version": r"-qt-(?P<version>[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]+)\.zip$",
                "files": {"launcher.zip": {"asset": r"^shadPS4QtLauncher-linux-qt-.*\.zip$"}}}
        with patch.object(upstream, "_json", return_value=releases):
            release = upstream._release(spec)
        self.assertEqual(release.version, "2026.11.19.1c35b9b")
        self.assertIsNone(release.sources["launcher.zip"].sha256)

    def test_a_forgejo_servers_newest_release(self) -> None:
        release = {"tag_name": "v0.2.1", "prerelease": False, "draft": False, "assets": [
            {"id": 7, "name": "Eden-Linux-v0.2.1-amd64-gcc-standard.AppImage", "size": 0,
             "browser_download_url": "https://example.org/v0.2.1/standard.AppImage"},
            {"id": 8, "name": "Eden-Linux-v0.2.1-amd64-clang-pgo.AppImage", "size": 0,
             "browser_download_url": "https://example.org/v0.2.1/pgo.AppImage"},
            {"id": 9, "name": "Eden-Linux-amd64-clang-pgo.AppImage.zsync", "size": 0,
             "browser_download_url": "https://example.org/v0.2.1/pgo.zsync"},
        ]}
        spec = tomllib.loads((recipe("eden") / "upstream.toml").read_text())
        with patch.object(upstream, "_json", return_value=release) as fetch:
            result = upstream._release(spec)
        fetch.assert_called_once_with("https://git.eden-emu.dev/api/v1/repos/eden-emu/eden/releases/latest")
        self.assertEqual(result.version, "0.2.1")
        self.assertEqual(result.sources["eden.AppImage"], upstream.Source("https://example.org/v0.2.1/pgo.AppImage", None))
        with patch.object(upstream, "_json", return_value={"tag_name": "v1", "assets": []}):
            self.assertEqual(
                upstream._forgejo_release({"forgejo": "h.org/o/r", "files": {"x": {"path": "a/b.png"}}}).sources["x"].url,
                "https://h.org/o/r/raw/tag/v1/a/b.png",
            )

    def test_a_branchs_newest_commit_without_releases(self) -> None:
        commit = {"sha": "0b47ad9", "commit": {"committer": {"date": "2026-12-17T16:30:16Z"}}}
        spec = tomllib.loads((recipe("sdl-gamecontrollerdb") / "upstream.toml").read_text())
        with patch.object(upstream, "_json", return_value=commit) as fetch:
            release = upstream._release(spec)
        fetch.assert_called_once_with("https://api.github.com/repos/mdqinc/SDL_GameControllerDB/commits/master")
        self.assertEqual(release.version, "20261217.163016")
        self.assertEqual(
            release.sources["gamecontrollerdb.txt"],
            upstream.Source("https://raw.githubusercontent.com/mdqinc/SDL_GameControllerDB/0b47ad9/gamecontrollerdb.txt", None),
        )
        self.assertEqual(release.identity, {"commit": "0b47ad9"})
        with patch.object(upstream, "_json", return_value=commit), self.assertRaises(LookupError):
            upstream._release({"github": "o/r", "branch": "main", "files": {"a.zip": {"asset": "a"}}})

    def test_a_changed_asset_name_stops_the_build(self) -> None:
        spec = {"github": "o/r", "files": {"a.zip": {"asset": "^nothing$"}}}
        with patch.object(upstream, "_json", return_value=_release()):
            with self.assertRaises(LookupError):
                upstream._release(spec)


class InstallTests(unittest.TestCase):
    def _install(self, build, release, downloaded: list[str]) -> list:
        """Run the step for ludusavi; return install_local_package's calls."""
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
            upstream.install_upstream_package("ludusavi", "max")
        return installs

    def test_a_download_cut_short_is_tried_again(self) -> None:
        body = b"x" * 3000
        responses = iter([_Response(body[:1000], len(body)), _Response(body, len(body))])
        with fake_build() as build, patch.object(upstream, "_open", side_effect=lambda _: next(responses)), \
                patch.object(upstream.time, "sleep"):
            path = build.path("/var/tmp/epic.deb")
            path.parent.mkdir(parents=True, exist_ok=True)
            sha256 = upstream._download(upstream.Source("https://example.org/epic.deb", None), path)

            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(sha256, hashlib.sha256(body).hexdigest())

    def test_a_download_always_cut_short_stops_the_build(self) -> None:
        with fake_build() as build, \
                patch.object(upstream, "_open", side_effect=lambda _: _Response(b"x" * 10, 3000)), \
                patch.object(upstream.time, "sleep"):
            path = build.path("/var/tmp/epic.deb")
            path.parent.mkdir(parents=True, exist_ok=True)
            with self.assertRaisesRegex(OSError, "10 of 3000 bytes"):
                upstream._download(upstream.Source("https://example.org/epic.deb", None), path)
            self.assertFalse(path.exists())
            self.assertFalse(path.with_name("epic.deb.part").exists())

    def test_built_once_per_release_and_reused_offline(self) -> None:
        def release(version):
            return lambda spec: upstream.Release(
                version, {"ludusavi.tar.gz": upstream.Source(f"https://example.org/{version}", None)},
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
            cache = build.path("/home/max/.cache/paru/clone/x86-64-setup-ludusavi")
            self.assertEqual([p.name for p in cache.iterdir() if p.is_dir()], [newer[0][1]])
            self.assertEqual(json.loads((cache / "upstream.json").read_text())["version"], "2.7")

    def test_the_cache_belongs_to_the_user_before_makepkg_builds_into_it(self) -> None:
        def release(spec):
            return upstream.Release("2.6", {"ludusavi.tar.gz": upstream.Source("https://example.org/c", None)}, {})

        with fake_build() as build:
            calls = []
            with patch.object(upstream, "chroot", side_effect=lambda command: calls.append(command)):
                self._install(build, release, [])
        self.assertEqual(calls[0], "chown max:max /home/max/.cache/paru/clone/x86-64-setup-ludusavi")

    def test_no_release_and_nothing_built_before_stops_the_build(self) -> None:
        with fake_build() as build, self.assertRaises(RuntimeError):
            self._install(build, OSError("no network"), [])


if __name__ == "__main__":
    unittest.main()

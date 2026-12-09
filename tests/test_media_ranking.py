import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from config.hosts import HOSTS
from tests.test_build_smoke import _built_host

_SCRIPT = Path(__file__).parents[1] / "config/service/media_ranking/media_ranking_export.py"
_spec = importlib.util.spec_from_file_location("media_ranking_export", _SCRIPT)
export = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export)

_WANTS = "/etc/systemd/user/x86-64-setup-proton-drive-ready.service.wants"


def _url(name: str, url: str) -> dict:
    return {"type": "url", "name": name, "url": url}


def _folder(name: str, *children: dict) -> dict:
    return {"type": "folder", "name": name, "children": list(children)}


def _bookmarks(*consume_children: dict) -> dict:
    bar = _folder(
        "Bookmarks bar",
        _folder("consume", *consume_children),
        _folder("produce", _url("μ rating", "https://work.example/")),
    )
    return {"roots": {"bookmark_bar": bar}}


class ExportTests(unittest.TestCase):
    def test_only_ranking_bookmarks_are_published(self) -> None:
        text = export.export(_bookmarks(
            _url("Bing Wallpaper Archive", "https://wallpaper.example/"),
            _folder(
                "play",
                _url("μ rating", "https://games.example/?a=1&b=2"),
                _url("# plays", "https://games.example/popular"),
                _url("Some Game - YouTube", "https://video.example/"),
            ),
        ))

        self.assertIn('<A HREF="https://games.example/?a=1&amp;b=2">μ rating</A>', text)
        self.assertIn("# plays", text)
        self.assertIn("<H3>media_ranking</H3>", text)
        self.assertIn("<H3>play</H3>", text)
        for private in ("wallpaper.example", "video.example", "work.example"):
            self.assertNotIn(private, text)

    def test_a_folder_without_ranking_bookmarks_is_left_out(self) -> None:
        text = export.export(_bookmarks(
            _folder("read", _folder("reading", _url("Kingdom · Ch.540", "https://m.example/"))),
            _url("# sales", "https://sales.example/"),
        ))

        self.assertNotIn("reading", text)
        self.assertNotIn("<H3>read</H3>", text)
        self.assertIn("sales.example", text)


class PublishTests(unittest.TestCase):
    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True
        ).stdout

    def test_a_change_is_committed_and_pushed_once(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            remote, repository = root / "remote.git", root / "repository"
            self._git("init", "--quiet", "--bare", "-b", "main", str(remote))
            self._git("clone", "--quiet", str(remote), str(repository))
            for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid")):
                self._git("-C", str(repository), "config", key, value)
            self._git("-C", str(repository), "commit", "--quiet", "--allow-empty", "-m", "Start")
            self._git("-C", str(repository), "push", "--quiet", "-u", "origin", "main")
            bookmarks = root / "Bookmarks"
            bookmarks.write_text(json.dumps(_bookmarks(_url("# sales", "https://a.example/"))))

            export.publish(bookmarks, repository)
            export.publish(bookmarks, repository)  # nothing changed: no commit

            log = self._git("--git-dir", str(remote), "log", "--format=%s", "main")
            self.assertEqual(log.splitlines(), ["Update the bookmarks from Brave", "Start"])
            published = self._git("--git-dir", str(remote), "show", "main:media_ranking.html")
            self.assertIn("a.example", published)


class SetupTests(unittest.TestCase):
    def test_only_the_desktop_publishes(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, _config):
                watched = build.path(f"{_WANTS}/x86-64-setup-media-ranking.path")
                self.assertEqual(watched.is_symlink(), host == "desktop")
                self.assertEqual(
                    build.path("/usr/local/bin/x86-64-setup-media-ranking").is_file(),
                    host == "desktop",
                )


if __name__ == "__main__":
    unittest.main()

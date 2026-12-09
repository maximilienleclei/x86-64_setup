import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.hosts import HOSTS
from test.test_build_smoke import _built_host

_SCRIPT = Path(__file__).parents[1] / "config/service/git_checkouts/git_checkouts.py"
_spec = importlib.util.spec_from_file_location("git_checkouts", _SCRIPT)
checkouts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checkouts)

_READY_WANTS = "/etc/systemd/user/x86-64-setup-proton-drive-ready.service.wants"


def _git(directory: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(directory), *args], check=True, capture_output=True, text=True
    ).stdout


def _executable(path: Path) -> bool:
    return bool(path.stat().st_mode & stat.S_IXUSR)


class GitCheckoutsTestCase(unittest.TestCase):
    """A Proton Drive folder, a records folder and remotes, all in a temporary directory."""

    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {
            "HOME": str(self.root / "home"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.folder = self.root / "Proton Drive"
        self.records = self.root / "private/secrets/git_remotes"
        self.cache = self.root / "cache"
        self.index = self.root / "sync-state.sqlite"
        self.folder.mkdir()
        self.logged: list[str] = []
        logging = patch.object(checkouts, "log", self.logged.append)
        logging.start()
        self.addCleanup(logging.stop)

    def remote(self, name: str, files: dict[str, str] | None = None, links: dict[str, str] | None = None,
               executable: tuple[str, ...] = (), branch: str = "main") -> str:
        """A bare repository with one commit on `branch`; its file:// URL."""
        bare = self.root / "remotes" / f"{name}.git"
        work = self.root / "work" / name
        bare.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", branch, str(bare)], check=True)
        subprocess.run(["git", "init", "-q", "-b", branch, str(work)], check=True)
        for path, text in (files or {}).items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_text(text)
        for path in executable:
            (work / path).chmod(0o755)
        for path, target in (links or {}).items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).symlink_to(target)
        _git(work, "add", "-A")
        _git(work, "commit", "-q", "-m", "Start")
        url = bare.as_uri()
        _git(work, "push", "-q", url, f"HEAD:{branch}")
        return url

    def synced_copy(self, name: str, path: str, links: str = "content") -> Path:
        """What Proton Drive brings of the work tree `name` at `path`: no .git, no executable bit,
        each link the content it points to ("content", an older client) or nothing ("missing")."""
        work = self.root / "work" / name
        target = self.folder / path
        for source in sorted(work.rglob("*")):
            relative = source.relative_to(work)
            if relative.parts[0] == ".git":
                continue
            destination = target / relative
            if source.is_symlink():
                if links == "content" and source.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(source.read_bytes())
            elif source.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
                destination.chmod(0o644)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def write_record(self, host: str, entries: dict) -> None:
        self.records.mkdir(parents=True, exist_ok=True)
        (self.records / f"{host}.json").write_text(json.dumps(entries))

    def record(self, host: str = "desktop") -> dict:
        checkouts.record(self.folder, self.records, host, self.index)
        return json.loads((self.records / f"{host}.json").read_text())

    def restore(self) -> None:
        checkouts.restore(self.folder, self.records, self.cache)

    def remote_nodes(self, *paths: str) -> None:
        db = sqlite3.connect(self.index)
        db.execute("CREATE TABLE IF NOT EXISTS remote_nodes (uid TEXT PRIMARY KEY, relPath TEXT NOT NULL UNIQUE)")
        db.execute("DELETE FROM remote_nodes")
        db.executemany("INSERT INTO remote_nodes VALUES (?, ?)", [(p, p) for p in ("", *paths)])
        db.commit()
        db.close()


class RecordTests(GitCheckoutsTestCase):
    def clone(self, url: str, path: str) -> Path:
        target = self.folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", url, str(target)], check=True)
        return target

    def test_git_that_writes_links_as_text_writes_them_as_links_again(self) -> None:
        # A clone made onto a filesystem without links (Proton Drive's folder, once) has core.symlinks false: its git
        # writes each link as a text file of its target, which Proton Drive then syncs. All three of legion's, the
        # MacBook's and the Deck's checkouts had it (2026-12-09)
        url = self.remote("site", {"README": "site\n"}, links={"latest": "README", "elsewhere": "README"})
        checkout = self.folder / "produce/site"
        checkout.parent.mkdir(parents=True)
        subprocess.run(["git", "-c", "core.symlinks=false", "clone", "-q", url, str(checkout)], check=True)
        _git(checkout, "config", "core.symlinks", "false")
        self.assertFalse((checkout / "latest").is_symlink())
        (checkout / "elsewhere").write_text("written here\n")  # Not the link's text: someone's, it stays

        self.record()

        setting = subprocess.run(["git", "-C", str(checkout), "config", "--local", "--get", "core.symlinks"],
                                 capture_output=True, text=True)
        self.assertEqual(setting.returncode, 1)  # Not set any more: git's own default, links as links
        self.assertEqual(os.readlink(checkout / "latest"), "README")
        self.assertEqual((checkout / "elsewhere").read_text(), "written here\n")
        self.assertIn("produce/site: links written as text files are links again: latest", self.logged)

    def test_checkouts_are_recorded_with_remote_and_branch(self) -> None:
        url = self.remote("site", {"README": "site\n"})
        self.clone(url, "produce/site")
        nested = self.clone(self.remote("inner", {"a": "a\n"}), "produce/site/vendor/inner")
        _git(nested, "remote", "rename", "origin", "upstream")
        # Not checkouts of their own: in node_modules, through a link, without a remote
        self.clone(self.remote("module", {"m": "m\n"}), "produce/site/node_modules/module")
        (self.folder / "link").symlink_to(self.folder / "produce")
        subprocess.run(["git", "init", "-q", str(self.folder / "local")], check=True)

        self.assertEqual(self.record(), {
            "produce/site": {"url": url, "remote": "origin", "branch": "main"},
            "produce/site/vendor/inner": {
                "url": (self.root / "remotes/inner.git").as_uri(), "remote": "upstream", "branch": "main"},
        })

    def test_in_a_home_only_proton_drive_s_folders_and_what_it_syncs_are_looked_at(self) -> None:
        url = self.remote("site", {"README": "site\n"})
        self.clone(url, "produce/site")
        self.clone(self.remote("app", {"a": "a\n"}), "app/Some App/repo")  # An app's own, in the home
        self.clone(self.remote("notes", {"n": "n\n"}), "produce/artificial_sapience_research")  # Nextcloud's
        self.remote_nodes("produce", "produce/site")
        with patch.object(checkouts, "SYNC_ONLY", ["consume", "exist", "produce"]):
            self.assertEqual(self.record(), {"produce/site": {"url": url, "remote": "origin", "branch": "main"}})

    def test_the_file_is_written_only_when_it_changes(self) -> None:
        url = self.remote("site", {"README": "site\n"})
        checkout = self.clone(url, "produce/site")
        self.record()
        written = (self.records / "desktop.json").stat().st_ino
        self.record()
        self.assertEqual((self.records / "desktop.json").stat().st_ino, written)

        _git(checkout, "remote", "set-url", "origin", "ssh://git@example.invalid/site.git")
        self.assertEqual(self.record()["produce/site"]["url"], "ssh://git@example.invalid/site.git")
        self.assertNotEqual((self.records / "desktop.json").stat().st_ino, written)

    def test_an_entry_stays_when_its_folder_leaves_this_machine(self) -> None:
        self.clone(self.remote("site", {"README": "site\n"}), "produce/site")
        self.record()
        shutil.rmtree(self.folder / "produce/site")
        self.remote_nodes("produce", "produce/site")

        self.assertIn("produce/site", self.record())

    def test_an_entry_goes_when_its_folder_is_gone_from_proton_drive(self) -> None:
        self.clone(self.remote("site", {"README": "site\n"}), "produce/site")
        self.record()
        shutil.rmtree(self.folder / "produce/site")
        self.remote_nodes("produce", "produce/other")

        self.assertEqual(self.record(), {})

    def test_an_entry_stays_when_proton_drive_s_database_cant_be_read(self) -> None:
        self.clone(self.remote("site", {"README": "site\n"}), "produce/site")
        self.record()
        shutil.rmtree(self.folder / "produce/site")
        for database in ("missing", "not a database", "empty"):
            with self.subTest(database=database):
                self.index.unlink(missing_ok=True)
                if database == "not a database":
                    self.index.write_text("garbage")
                elif database == "empty":
                    self.remote_nodes()
                    sqlite3.connect(self.index).execute("DELETE FROM remote_nodes").connection.commit()
                self.assertIn("produce/site", self.record())


class RestoreTests(GitCheckoutsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = self.remote(
            "site",
            {"README": "site\n", "build.sh": "#!/bin/sh\n", "doc/notes": "notes\n", "edited": "old\n"},
            links={"latest": "README", "doc/up": "../README", "doc/chain": "up", "outside": "/nonexistent/x86-64-setup-target"},
            executable=("build.sh",),
        )
        self.write_record("legion", {"produce/site": {"url": self.url, "remote": "origin", "branch": "main"}})

    def test_git_comes_back_and_proton_drive_s_changes_are_undone(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        (checkout / "edited").write_text("new, not pushed\n")
        (checkout / "untracked").write_text("mine\n")

        self.restore()

        self.assertEqual(_git(checkout, "rev-parse", "HEAD"), _git(self.root / "work/site", "rev-parse", "HEAD"))
        self.assertEqual(_git(checkout, "symbolic-ref", "--short", "HEAD").strip(), "main")
        self.assertTrue(_executable(checkout / "build.sh"))
        for link, target in (("latest", "README"), ("doc/up", "../README"), ("doc/chain", "up")):
            self.assertEqual(os.readlink(checkout / link), target)
        # Its own changes stay
        self.assertEqual((checkout / "edited").read_text(), "new, not pushed\n")
        self.assertEqual((checkout / "untracked").read_text(), "mine\n")
        self.assertEqual(_git(checkout, "status", "--porcelain"), " M edited\n?? untracked\n")
        self.assertIn("produce/site: local changes kept: edited", self.logged)
        self.assertFalse((checkout / ".git" / checkouts.INCOMPLETE).exists())
        self.assertFalse(list(self.cache.iterdir()))

    def test_a_missing_link_comes_back(self) -> None:
        checkout = self.synced_copy("site", "produce/site", links="missing")

        self.restore()

        self.assertEqual(os.readlink(checkout / "latest"), "README")
        self.assertEqual(os.readlink(checkout / "outside"), "/nonexistent/x86-64-setup-target")
        self.assertEqual(_git(checkout, "status", "--porcelain"), "")

    def test_a_file_in_place_of_a_link_with_other_content_stays(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        (checkout / "latest").write_text("written here\n")
        (checkout / "outside").write_text("unknown\n")

        self.restore()

        self.assertEqual((checkout / "latest").read_text(), "written here\n")
        self.assertFalse((checkout / "latest").is_symlink())
        self.assertFalse((checkout / "outside").is_symlink())
        self.assertIn("produce/site: local changes kept: latest", self.logged)

    def test_an_executable_file_with_other_content_stays(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        (checkout / "build.sh").write_text("#!/bin/sh\necho changed\n")

        self.restore()

        self.assertFalse(_executable(checkout / "build.sh"))
        self.assertEqual((checkout / "build.sh").read_text(), "#!/bin/sh\necho changed\n")

    def test_a_checkout_with_a_git_is_never_touched(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        before = sorted(str(p) for p in (checkout / ".git").rglob("*"))

        self.restore()

        self.assertEqual(sorted(str(p) for p in (checkout / ".git").rglob("*")), before)
        self.assertFalse(_executable(checkout / "build.sh"))

    def test_a_folder_not_here_is_left_alone(self) -> None:
        self.restore()

        self.assertFalse((self.folder / "produce").exists())

    def test_an_unreachable_remote_changes_nothing(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        self.write_record("legion", {"produce/site": {"url": (self.root / "nowhere.git").as_uri(), "branch": "main"}})

        self.restore()

        self.assertFalse((checkout / ".git").exists())
        self.assertFalse((checkout / "latest").is_symlink())
        self.assertTrue(any("can't be cloned, tried again next time" in line for line in self.logged))

    def test_machines_that_record_different_remotes_skip_the_path(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        self.write_record("desktop", {"produce/site": {"url": "ssh://git@example.invalid/other.git"}})

        self.restore()

        self.assertFalse((checkout / ".git").exists())
        self.assertIn("produce/site: the machines record different remotes, skipped", self.logged)

    def test_the_recorded_branch_is_checked_out(self) -> None:
        work = self.root / "work/site"
        _git(work, "switch", "-q", "-c", "draft")
        (work / "README").write_text("draft\n")
        _git(work, "commit", "-q", "-am", "Draft")
        _git(work, "push", "-q", self.url, "draft")
        checkout = self.synced_copy("site", "produce/site")
        self.write_record("legion", {"produce/site": {"url": self.url, "remote": "origin", "branch": "draft"}})

        self.restore()

        self.assertEqual(_git(checkout, "symbolic-ref", "--short", "HEAD").strip(), "draft")
        self.assertEqual(_git(checkout, "rev-parse", "--abbrev-ref", "@{u}").strip(), "origin/draft")
        self.assertEqual(_git(checkout, "status", "--porcelain"), "")

    def test_an_interrupted_restore_starts_again(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        (checkout / ".git").mkdir()
        (checkout / ".git" / checkouts.INCOMPLETE).touch()

        self.restore()

        self.assertEqual(_git(checkout, "status", "--porcelain"), "")
        self.assertFalse((checkout / ".git" / checkouts.INCOMPLETE).exists())

    def test_git_is_copied_in_from_another_filesystem(self) -> None:
        checkout = self.synced_copy("site", "produce/site")
        real_stat = Path.stat

        def other_device(path: Path, *args, **kwargs):
            result = real_stat(path, *args, **kwargs)
            if path.name == ".git":
                return os.stat_result((*result[:2], result.st_dev + 1, *result[3:]))
            return result

        with patch.object(Path, "stat", other_device):
            self.restore()

        self.assertEqual(_git(checkout, "status", "--porcelain"), "")
        self.assertFalse((checkout / ".git" / checkouts.INCOMPLETE).exists())

    def test_a_checkout_inside_another_comes_back_after_it(self) -> None:
        outer_url = self.remote("outer", {".gitignore": "/inner/\n", "a": "a\n"})
        self.synced_copy("outer", "produce/outer")
        inner = self.synced_copy("site", "produce/outer/inner")
        self.write_record("legion", {
            "produce/outer/inner": {"url": self.url, "remote": "origin", "branch": "main"},
            "produce/outer": {"url": outer_url, "remote": "origin", "branch": "main"},
        })

        self.restore()

        self.assertEqual(_git(self.folder / "produce/outer", "status", "--porcelain"), "")
        self.assertEqual(_git(inner, "status", "--porcelain"), "")
        self.assertEqual(os.readlink(inner / "latest"), "README")

    def test_a_folder_the_outer_checkout_tracks_is_not_a_checkout(self) -> None:
        self.write_record("legion", {
            "produce/site/docs": {"url": self.url, "remote": "origin", "branch": "main"},
            "produce/site": {"url": self.url, "remote": "origin", "branch": "main"},
        })
        checkout = self.synced_copy("site", "produce/site")

        self.restore()

        self.assertTrue((checkout / ".git").is_dir())
        self.assertFalse((checkout / "doc/.git").exists())


class MainTests(GitCheckoutsTestCase):
    def test_nothing_happens_before_proton_drive_is_ready(self) -> None:
        config = self.root / "git-checkouts"
        config.write_text(json.dumps({"records": str(self.records)}))
        with (
            patch.object(checkouts, "CONFIG", config),
            patch.object(checkouts, "FOLDER", self.folder),
            patch.object(checkouts, "restore") as restore,
            patch.object(checkouts, "record") as record,
        ):
            self.assertEqual(checkouts.main(), 0)
        restore.assert_not_called()
        record.assert_not_called()


class InstallTests(unittest.TestCase):
    def test_every_host_runs_it_once_proton_drive_is_ready_and_every_10_minutes(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, _config):
                self.assertTrue(os.access(build.path("/usr/local/bin/x86-64-setup-git-checkouts"), os.X_OK))
                config = json.loads(build.read("/etc/x86-64-setup/git-checkouts"))
                self.assertEqual(config["records"],
                                 "/home/max/produce/x86-64_setup/private/secrets/git_remotes")
                self.assertTrue(build.path(f"{_READY_WANTS}/x86-64-setup-git-checkouts.service").is_symlink())
                self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-git-checkouts.timer").exists())  # No schedule
                service = build.read("/etc/systemd/user/x86-64-setup-git-checkouts.service")
                self.assertIn("Requisite=x86-64-setup-proton-drive-ready.service\n", service)
                self.assertIn("WantedBy=x86-64-setup-proton-drive-ready.service\n", service)


if __name__ == "__main__":
    unittest.main()

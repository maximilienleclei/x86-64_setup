#!/usr/bin/env python3
"""Tests of the tray's menu, status lines and control socket requests, without GTK, a desktop or a real socket.

Run: python3 linux/tray/test_proton_drive_tray.py
"""
import datetime
import importlib.util
import json
import os
import shutil
import socket
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def load_tray():
    """Imports the tray with stand-ins for GTK and the indicator library, so only its plain functions run."""
    gi = types.ModuleType("gi")
    gi.require_version = lambda *_args: None
    repository = types.ModuleType("gi.repository")
    for name in ("GLib", "Gtk", "AyatanaAppIndicator3"):
        setattr(repository, name, mock.MagicMock())
    gi.repository = repository
    with mock.patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}):
        spec = importlib.util.spec_from_file_location("proton_drive_tray", os.path.join(HERE, "proton_drive_tray.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


tray = load_tray()


class FakeSocket:
    """Answers one request with canned bytes, in pieces, and records what was sent."""

    def __init__(self, reply=b"", fail_with=None):
        self.chunks = [reply[i : i + 7] for i in range(0, len(reply), 7)]
        self.fail_with = fail_with
        self.sent = b""
        self.timeout = None
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendall(self, data):
        self.sent += data

    def recv(self, _size):
        if self.fail_with is not None:
            raise self.fail_with
        return self.chunks.pop(0) if self.chunks else b""

    def close(self):
        self.closed = True


class ControlSocketPathTest(unittest.TestCase):
    def test_follows_the_daemons_rule(self):
        self.assertEqual(
            tray.control_socket_path({"XDG_RUNTIME_DIR": "/run/user/1000"}, uid=1000),
            "/run/user/1000/protondrive/control.sock",
        )
        # No runtime dir (or an empty one): the temp dir as Node's os.tmpdir() finds it
        self.assertEqual(tray.control_socket_path({}, uid=1000), "/tmp/protondrive-1000/control.sock")
        self.assertEqual(tray.control_socket_path({"XDG_RUNTIME_DIR": ""}, uid=7), "/tmp/protondrive-7/control.sock")
        self.assertEqual(
            tray.control_socket_path({"TMPDIR": "/var/tmp/me/"}, uid=7), "/var/tmp/me/protondrive-7/control.sock"
        )
        self.assertEqual(tray.control_socket_path({"TMP": "/scratch"}, uid=7), "/scratch/protondrive-7/control.sock")


class SocketFolderTest(unittest.TestCase):
    """Final review M-5: in the /tmp fallback anyone can make the socket's folder first; the daemon's is the user's
    and 0700, and the tray never connects through any other."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pd-tray-")
        os.chmod(self.dir, 0o700)
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(os.chmod, self.dir, 0o700)
        self.sock = os.path.join(self.dir, "control.sock")

    def test_only_a_private_folder_of_the_users_is_trusted(self):
        uid = os.getuid()
        self.assertIsNone(tray.socket_dir_problem(self.sock, uid))
        # Missing: no daemon runs, which connecting says
        self.assertIsNone(tray.socket_dir_problem(os.path.join(self.dir, "missing", "control.sock"), uid))
        for mode in (0o755, 0o770, 0o701, 0o1777):
            os.chmod(self.dir, mode)
            self.assertIn(self.dir, tray.socket_dir_problem(self.sock, uid) or "", oct(mode))
        os.chmod(self.dir, 0o700)
        self.assertIsNotNone(tray.socket_dir_problem("/control.sock", uid))  # root's
        self.assertIsNotNone(tray.socket_dir_problem(self.sock, uid + 1))
        link = self.dir + ".link"
        os.symlink(self.dir, link)
        self.addCleanup(os.remove, link)
        self.assertIsNotNone(tray.socket_dir_problem(os.path.join(link, "control.sock"), uid))

    def test_never_connects_through_a_folder_others_can_write(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(self.sock)
        server.listen(1)
        server.setblocking(False)
        os.chmod(self.dir, 0o777)
        with self.assertRaises(tray.ControlError) as refused:
            tray.connect_control_socket(self.sock)
        self.assertIn("isn't private", str(refused.exception))
        with self.assertRaises(BlockingIOError):
            server.accept()  # nothing connected
        os.chmod(self.dir, 0o700)
        tray.connect_control_socket(self.sock).close()


class RequestTest(unittest.TestCase):
    def test_builds_a_closing_http_request_with_a_json_body(self):
        self.assertEqual(
            tray.build_request("POST", "/drive/move", {}),
            b"POST /drive/move HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n"
            b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
        )
        self.assertEqual(
            tray.build_request("GET", "/availability?path=x"),
            b"GET /availability?path=x HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n\r\n",
        )

    def test_reads_a_reply_and_turns_an_error_status_into_the_daemons_message(self):
        self.assertEqual(tray.parse_response(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{\"ok\":true}  junk"), {"ok": True})
        self.assertEqual(tray.parse_response(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{\"ok\":true}"), {"ok": True})
        with self.assertRaises(tray.ControlError) as refused:
            tray.parse_response(b"HTTP/1.1 400 Bad Request\r\n\r\n" + json.dumps({"error": "The drive is stopping"}).encode())
        self.assertEqual(str(refused.exception), "The drive is stopping")
        with self.assertRaises(tray.ControlError) as bare:
            tray.parse_response(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        self.assertEqual(str(bare.exception), "The Proton Drive background service answered 502")
        for raw in (b"", b"garbage", b"HTTP/1.1 OK\r\n\r\n{}", b"HTTP/1.1 200 OK\r\n\r\nnot json"):
            with self.assertRaises(tray.ControlError):
                tray.parse_response(raw)

    def test_sends_over_the_socket_it_is_given_and_reads_to_the_end(self):
        fake = FakeSocket(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{\"ok\":true}")
        self.assertEqual(tray.control_request("POST", "/drive/move", {}, timeout=3, connect=lambda: fake), {"ok": True})
        self.assertTrue(fake.sent.startswith(b"POST /drive/move HTTP/1.1\r\n"))
        self.assertEqual(fake.timeout, 3)
        self.assertTrue(fake.closed)

    def test_a_slow_daemon_is_still_working_and_a_missing_one_is_unreachable(self):
        slow = FakeSocket(fail_with=socket.timeout("timed out"))
        with self.assertRaises(tray.ControlError) as waited:
            tray.control_request("POST", "/drive/move", {}, connect=lambda: slow)
        self.assertIn("still", str(waited.exception).lower())
        self.assertTrue(slow.closed)

        def refuse():
            raise FileNotFoundError(2, "No such file or directory")

        with self.assertRaises(tray.ControlError) as missing:
            tray.control_request("POST", "/drive/move", {}, connect=refuse)
        self.assertIn("Can't reach the Proton Drive background service", str(missing.exception))


class LabelsTest(unittest.TestCase):
    def test_labels_follow_the_copy(self):
        self.assertEqual(tray.OPEN_DRIVE_LABEL, "Open Proton Drive")
        self.assertEqual(tray.VIEW_ONLINE_LABEL, "View Online")
        self.assertEqual(tray.CHOOSE_FILES_LABEL, "Choose files…")

    def test_the_app_the_trash_and_mount_are_gone(self):
        for gone in ("APP_LABEL", "OPEN_TRASH_LABEL", "MOUNT_LABEL", "offers_mount", "trash_tooltip"):
            self.assertFalse(hasattr(tray, gone), gone)


class AppIdTest(unittest.TestCase):
    # #413: the app's own ID, off Proton's namespace
    def test_the_notification_carries_the_apps_icon(self):
        with mock.patch.object(tray, "spawn_detached") as spawn:
            tray.notify("t", "b")
        self.assertIn("--icon=net.leclei.ProtonDrive", spawn.call_args.args[0])

    # "--" before the title and body, so an error that starts with "-" is text, and the body's markup escaped (the
    # title is plain text, which the desktop shows as it is)
    def test_notify_send_gets_dashdash_and_only_the_body_is_markup_escaped(self):
        with mock.patch.object(tray, "spawn_detached") as spawn:
            tray.notify("Tom & Jerry <b>", "-h & <i>x</i>")
        argv = spawn.call_args.args[0]
        self.assertEqual(argv[0], "notify-send")
        self.assertEqual(argv[-3:], ["--", "Tom & Jerry <b>", "-h &amp; &lt;i&gt;x&lt;/i&gt;"])
        self.assertEqual(argv.index("--"), len(argv) - 3)

    def test_the_indicator_is_named_for_the_app(self):
        tray.AppIndicator.Indicator.new.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"):
            tray.ProtonDriveTrayIndicator()
        self.assertEqual(tray.AppIndicator.Indicator.new.call_args.args[0], "net.leclei.ProtonDrive.tray")


def status(**over):
    """A daemon status as /api/status sends it: signed in, idle, nothing wrong."""
    base = {
        "state": "idle",
        "loggedIn": True,
        "settings": {"paused": False},
        "stats": {"unresolvedConflicts": 0, "errorItems": 0},
        "activeTransfers": [],
        "vfs": {"reason": None},
    }
    base.update(over)
    return base


def transfer(direction, rel_path="a.txt"):
    return {"direction": direction, "relPath": rel_path, "bytesTransferred": 1, "totalBytes": 2}


class MenuTest(unittest.TestCase):
    """The menu, Dropbox-like: status, storage, problems; the folder, the web, Choose files…; sync; quit."""

    def build(self):
        tray.Gtk.MenuItem.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"):
            return tray.ProtonDriveTrayIndicator()

    def labels(self):
        return [c.kwargs.get("label") for c in tray.Gtk.MenuItem.call_args_list]

    def test_the_menu_items_in_order(self):
        self.build()
        labels = [l for l in self.labels() if l is not None]
        expected = [
            tray.OPEN_DRIVE_LABEL,
            tray.VIEW_ONLINE_LABEL,
            tray.CHOOSE_FILES_LABEL,
            "Sync Now",
            "Pause Sync",
            "For 1 hour",
            "Until tomorrow",
            "Until I resume",
            "Resume Sync",
            "Quit Proton Drive",
        ]
        holds = [tray.FILES_DELETE_LABEL, tray.FILES_KEEP_LABEL]
        self.assertEqual(labels, ["Starting…", tray.SIGN_IN_LABEL, "", ""] + holds + expected)
        # Gone: the account line, the local-sync line and the separate folder item
        for gone in ("Open Proton Drive Folder", "Proton Drive", "Status & Settings…", "Open Proton Drive Trash",
                     "Mount Proton Drive"):
            self.assertNotIn(gone, labels)
        self.assertFalse(any(l.startswith("Local Sync") or l.startswith("Checking local") for l in labels))

    def test_open_proton_drive_opens_the_drive_in_files(self):
        indicator = types.SimpleNamespace(sync_dir="/home/u/ProtonDrive")
        with mock.patch.object(tray, "spawn_detached") as spawn:
            tray.ProtonDriveTrayIndicator.on_open_drive(indicator, None)
        spawn.assert_called_once_with(["xdg-open", "/home/u/ProtonDrive"])

    def test_view_online_opens_proton_drive_on_the_web(self):
        with mock.patch.object(tray, "spawn_detached") as spawn:
            tray.ProtonDriveTrayIndicator.on_view_online(object(), None)
        spawn.assert_called_once_with(["xdg-open", "https://drive.proton.me"])

    def test_choose_files_opens_the_installed_chooser(self):
        with mock.patch.object(tray.os.path, "isfile", lambda p: p == "/usr/share/proton_drive/choose_files.py"), \
                mock.patch.object(tray, "spawn_detached") as spawn:
            tray.ProtonDriveTrayIndicator.on_choose_files(object(), None)
        spawn.assert_called_once_with(["/usr/share/proton_drive/choose_files.py"])

    def test_choose_files_falls_back_to_the_source_tree(self):
        dev = os.path.abspath(os.path.join(HERE, "..", "chooser", "choose_files.py"))
        self.assertEqual(tray.chooser_candidates(), ["/usr/share/proton_drive/choose_files.py", dev])
        with mock.patch.object(tray.os.path, "isfile", lambda p: p == dev), \
                mock.patch.object(tray, "spawn_detached") as spawn:
            tray.ProtonDriveTrayIndicator.on_choose_files(object(), None)
        spawn.assert_called_once_with([dev])

    def test_choose_files_says_so_when_the_chooser_is_missing(self):
        with mock.patch.object(tray.os.path, "isfile", lambda p: False), \
                mock.patch.object(tray, "spawn_detached") as spawn, mock.patch.object(tray, "notify") as notify:
            tray.ProtonDriveTrayIndicator.on_choose_files(object(), None)
        spawn.assert_not_called()
        notify.assert_called_once()

    def test_the_menu_offers_choose_files(self):
        indicator = self.build()
        self.assertIn(tray.CHOOSE_FILES_LABEL, self.labels())
        item = indicator.choose_files_item
        item.connect.assert_any_call("activate", indicator.on_choose_files)
        indicator.menu.append.assert_any_call(item)

    def test_the_problems_item_is_hidden_until_there_are_problems_and_says_what_they_are(self):
        indicator = self.build()
        item = indicator.problems_item
        item.set_no_show_all.assert_called_with(True)
        # Not the sync folder: what the problems are, and what can be done
        item.connect.assert_any_call("activate", indicator.on_problems)

    def test_nothing_spawns_or_stops_the_old_app(self):
        with open(os.path.join(HERE, "proton_drive_tray.py"), encoding="utf-8") as f:
            self.assertNotIn("protondrive-gui", f.read())

    def test_quit_asks_the_daemon_to_quit_and_ends_the_tray(self):
        sent = []
        with mock.patch.object(tray.urllib.request, "urlopen", lambda req, timeout=None: sent.append(req.full_url)):
            tray.ProtonDriveTrayIndicator.on_quit(object(), None)
        self.assertEqual(sent, [tray.DAEMON_URL + "/api/quit"])
        tray.Gtk.main_quit.assert_called()


class StatusLineTest(unittest.TestCase):
    """The tray says what the app's Home says, in the same words (#98, #191)."""

    def test_up_to_date(self):
        self.assertEqual(tray.status_line(status()), ("Up to date", "protondrive-tray-idle"))

    def test_signed_out_either_way(self):
        self.assertEqual(tray.status_line(status(loggedIn=False))[0], "Signed out")
        self.assertEqual(tray.status_line(status(state="unauthenticated"))[0], "Signed out")
        self.assertEqual(tray.status_line(status(loggedIn=False))[1], "protondrive-tray-error")

    def test_paused_from_either_field(self):
        self.assertEqual(tray.status_line(status(state="paused")), ("Paused", "protondrive-tray-paused"))
        self.assertEqual(tray.status_line(status(settings={"paused": True}))[0], "Paused")

    def test_what_moves(self):
        syncing = lambda transfers: tray.status_line(status(state="syncing", activeTransfers=transfers))  # noqa: E731
        self.assertEqual(syncing([]), ("Checking for changes…", "protondrive-tray-checking"))
        self.assertEqual(syncing([transfer("upload")])[1], "protondrive-tray-syncing")
        self.assertEqual(syncing([transfer("upload")] * 3)[0], "Uploading 3 files")
        self.assertEqual(syncing([transfer("download", "docs/report.pdf")])[0], "Downloading report.pdf")
        self.assertEqual(syncing([transfer("upload")] * 2 + [transfer("download")])[0], "Syncing 3 files")

    def test_a_file_waiting_to_upload_is_not_only_checking(self):
        waiting = lambda n: tray.status_line(status(state="syncing", pendingUploads=n))  # noqa: E731
        self.assertEqual(waiting(1), ("1 file waiting to upload", "protondrive-tray-syncing"))
        self.assertEqual(waiting(2), ("2 files waiting to upload", "protondrive-tray-syncing"))

    def test_never_shows_engine_text(self):
        text, _icon = tray.status_line(status(state="syncing", currentAction="Listing /my-files/deployment"))
        self.assertNotIn("/my-files", text)
        self.assertNotIn("Listing", text)

    def test_moving_files(self):
        moving = status(vfs={"reason": "moving"})
        self.assertEqual(tray.status_line(moving)[0], "Moving files…")

    def test_problems(self):
        # The count is on the clickable item just below (problems_label); the greyed line doesn't repeat it
        self.assertEqual(tray.status_line(status(stats={"unresolvedConflicts": 1, "errorItems": 0})),
                         ("Needs attention", "protondrive-tray-error"))
        self.assertEqual(tray.problems_label(1), "⚠ 1 problem needs you")
        self.assertEqual(tray.problems_label(3), "⚠ 3 problems need you")

    def test_each_problem_counted_is_said_in_words(self):
        cases = [
            status(lastError="Could not sync Docs/a.txt: File or folder not found"),
            status(stats={"unresolvedConflicts": 2, "errorItems": 0}),
            status(stats={"cutShortFiles": 5, "errorItems": 0}),
            status(stats={"errorItems": 3}, lastError="Could not sync 3 items (a: x, and others)"),
            status(filesMissing={"root": "/x", "names": ["Docs"], "items": 2}, lastError="2 items are missing"),
            status(vfs={"reason": "move-failed", "error": "EIO", "move": {"kind": "relocation", "error": "EIO",
                                                                         "actions": ["move-back", "retry"]}}),
        ]
        for case in cases:
            with self.subTest(case=case):
                lines = tray.problem_lines(case)
                self.assertTrue(lines)  # every problem counted is said
                self.assertEqual(len(lines), len(set(lines)))
                self.assertLessEqual(len(lines), tray.problem_count(case))
        self.assertEqual(tray.problem_lines(status()), [])

    def test_a_sync_error_is_shown_as_it_is_and_can_be_tried_again(self):
        error = "Could not sync Docs/a.txt: File or folder not found"
        self.assertIn(error, tray.problem_lines(status(lastError=error)))
        self.assertTrue(tray.can_try_again(status(lastError=error)))
        self.assertTrue(tray.can_try_again(status(stats={"errorItems": 1})))
        self.assertFalse(tray.can_try_again(status(stats={"unresolvedConflicts": 1, "errorItems": 0})))

    def test_conflicts_say_how_to_choose(self):
        lines = tray.problem_lines(status(stats={"unresolvedConflicts": 2, "errorItems": 0}))
        self.assertEqual(len(lines), 1)
        self.assertIn("2 files", lines[0])
        self.assertIn("proton_drive conflicts", lines[0])

    def test_an_error_with_no_message_is_not_up_to_date(self):
        self.assertEqual(tray.status_line(status(state="error"))[0], "Sync stopped")

    def test_downloads_waiting_for_room_are_not_up_to_date(self):
        waiting = {"items": 2, "bytes": 10}
        self.assertEqual(tray.status_line(status(waitingForRoom=waiting)),
                         ("Waiting for disk space", "protondrive-tray-error"))
        self.assertEqual(tray.status_line(status(waitingForRoom=None)), ("Up to date", "protondrive-tray-idle"))

    def test_storage_line(self):
        gb = 1024 ** 3
        self.assertEqual(tray.storage_line({"usedSpace": int(13.57 * gb), "maxSpace": 510 * gb}),
                         "13.6 GB of 510.0 GB used")
        self.assertIsNone(tray.storage_line({}))
        self.assertIsNone(tray.storage_line({"usedSpace": 5, "maxSpace": 0}))


class LongNamesTest(unittest.TestCase):
    def test_a_long_file_name_is_shortened_in_the_middle(self):
        name = "a-very-long-file-name-" * 6 + "end.docx"
        text, _ = tray.status_line(status(state="syncing", activeTransfers=[transfer("upload", "Docs/" + name)]))
        self.assertLessEqual(len(text), len("Uploading ") + tray.NAME_LIMIT)
        self.assertTrue(text.startswith("Uploading a-very-long"))
        self.assertTrue(text.endswith("end.docx"))
        self.assertIn("…", text)
        # A short name is left alone
        self.assertEqual(tray.status_line(status(state="syncing", activeTransfers=[transfer("upload", "a.txt")]))[0],
                         "Uploading a.txt")


class PollTest(unittest.TestCase):
    """poll_status against a fake daemon answer: what the menu shows."""

    def poll(self, answer):
        tray.Gtk.MenuItem.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"):
            indicator = tray.ProtonDriveTrayIndicator()
        for name in ("status_item", "storage_item", "problems_item", "pause_item", "resume_item", "files_delete_item",
                     "files_keep_item", "sign_in_item"):
            setattr(indicator, name, mock.MagicMock())
        indicator.indicator = mock.MagicMock()

        def urlopen(_req, timeout=None):
            if isinstance(answer, Exception):
                raise answer
            reply = mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps(answer).encode()
            return reply

        with mock.patch.object(tray.urllib.request, "urlopen", urlopen):
            tray.ProtonDriveTrayIndicator.poll_status(indicator)
        return indicator

    def poll_again(self, indicator, answer):
        """One more poll of the same tray, as its timer does."""
        def urlopen(_req, timeout=None):
            if isinstance(answer, Exception):
                raise answer
            reply = mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps(answer).encode()
            return reply

        with mock.patch.object(tray.urllib.request, "urlopen", urlopen):
            tray.ProtonDriveTrayIndicator.poll_status(indicator)

    def test_syncing_turns_the_badge_until_it_is_done(self):
        tray.GLib.reset_mock()
        tray.GLib.timeout_add.return_value = 42
        ind = self.poll(status(state="syncing", activeTransfers=[{"direction": "upload", "relPath": "b.txt"}]))
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-syncing-0", "Uploading b.txt")
        tray.GLib.timeout_add.assert_called_once()
        interval, step = tray.GLib.timeout_add.call_args.args
        self.assertEqual(interval, tray.SYNCING_FRAME_MS)

        # Each tick shows the next frame, round and round
        for n in range(1, tray.SYNCING_FRAMES + 1):
            self.assertTrue(step())
            ind.indicator.set_icon_full.assert_called_with(
                f"protondrive-tray-syncing-{n % tray.SYNCING_FRAMES}", "Uploading b.txt")

        # Still syncing: the same animation goes on (no second timer), with the new line
        self.poll_again(ind, status(state="syncing", activeTransfers=[{"direction": "upload", "relPath": "a.txt"}]))
        tray.GLib.timeout_add.assert_called_once()
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-syncing-0", "Uploading a.txt")
        step()
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-syncing-1", "Uploading a.txt")

        # Done: the timer goes and the idle icon stays
        self.poll_again(ind, status())
        tray.GLib.source_remove.assert_called_once_with(42)
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-idle", "Up to date")

    def test_a_walk_with_nothing_moving_has_a_still_icon_of_its_own(self):
        tray.GLib.reset_mock()
        tray.GLib.timeout_add.return_value = 42
        ind = self.poll(status(state="syncing"))
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-checking", "Checking for changes…")
        tray.GLib.timeout_add.assert_not_called()

        # A file moves during the walk: the arrow turns, until only the walk is left
        self.poll_again(ind, status(state="syncing", activeTransfers=[{"direction": "download", "relPath": "a.txt"}]))
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-syncing-0", "Downloading a.txt")
        self.poll_again(ind, status(state="syncing"))
        tray.GLib.source_remove.assert_called_once_with(42)
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-checking", "Checking for changes…")

    def test_the_checking_icon_is_shipped(self):
        assets = Path(__file__).resolve().parents[2] / "assets/app-icon/tray"
        self.assertTrue((assets / f"{tray.CHECKING_ICON}.png").is_file())

    def test_every_syncing_frame_is_shipped(self):
        assets = Path(__file__).resolve().parents[2] / "assets/app-icon/tray"
        for n in range(tray.SYNCING_FRAMES):
            self.assertTrue((assets / f"protondrive-tray-syncing-{n}.png").is_file(), n)

    def test_up_to_date_with_storage_and_no_problems(self):
        gb = 1024 ** 3
        ind = self.poll(status(account={"usedSpace": 2 * gb, "maxSpace": 10 * gb}))
        ind.status_item.set_label.assert_called_with("Up to date")
        ind.storage_item.set_label.assert_called_with("2.0 GB of 10.0 GB used")
        ind.storage_item.set_visible.assert_called_with(True)
        ind.problems_item.set_visible.assert_called_with(False)
        ind.pause_item.set_visible.assert_called_with(True)
        ind.indicator.set_icon_full.assert_called_with("protondrive-tray-idle", "Up to date")

    def test_problems_show_the_item_with_the_count(self):
        ind = self.poll(status(stats={"unresolvedConflicts": 2, "errorItems": 0}))
        ind.status_item.set_label.assert_called_with("Needs attention")
        ind.problems_item.set_label.assert_called_with("⚠ 2 problems need you")
        ind.problems_item.set_visible.assert_called_with(True)

    def test_signed_out_by_either_field_shows_no_problems_item(self):
        for answer in (status(loggedIn=False, lastError="x"), status(state="unauthenticated", lastError="x")):
            ind = self.poll(answer)
            ind.status_item.set_label.assert_called_with("Signed out")
            ind.problems_item.set_visible.assert_called_with(False)

    def test_signed_out_offers_to_sign_in(self):
        for answer in (status(loggedIn=False), status(state="unauthenticated")):
            self.poll(answer).sign_in_item.set_visible.assert_called_with(True)
        self.poll(status()).sign_in_item.set_visible.assert_called_with(False)

    def test_sign_in_opens_the_cli_sign_in(self):
        with mock.patch.object(tray, "spawn_detached") as spawn:
            tray.ProtonDriveTrayIndicator.on_sign_in(mock.MagicMock(), None)
        spawn.assert_called_once_with(["proton_drive", "auth", "login"])

    def test_paused_offers_resume(self):
        ind = self.poll(status(state="paused"))
        ind.pause_item.set_visible.assert_called_with(False)
        ind.resume_item.set_visible.assert_called_with(True)

    def test_not_paused_offers_the_pause_choices(self):
        ind = self.poll(status())
        ind.pause_item.set_visible.assert_called_with(True)
        ind.resume_item.set_visible.assert_called_with(False)

    def test_paused_until_a_time_says_so(self):
        until = int((datetime.datetime.now() + datetime.timedelta(minutes=30)).timestamp() * 1000)
        ind = self.poll(status(state="paused", settings={"paused": True, "pausedUntil": until}))
        label = ind.status_item.set_label.call_args.args[0]
        self.assertTrue(label.startswith("Paused until "), label)

    def test_null_fields_are_not_mistaken_for_an_offline_daemon(self):
        ind = self.poll(status(settings=None, stats=None, account=None, activeTransfers=None))
        ind.status_item.set_label.assert_called_with("Up to date")

    def test_unreachable_daemon(self):
        ind = self.poll(OSError("connection refused"))
        for _ in range(tray.UNREACHABLE_AFTER - 1):
            self.poll_again(ind, OSError("connection refused"))
        ind.status_item.set_label.assert_called_with("Can't reach Proton Drive's background service")
        ind.storage_item.set_visible.assert_called_with(False)
        ind.problems_item.set_visible.assert_called_with(False)

    def test_a_slow_or_missed_answer_keeps_the_last_status_until_several_in_a_row(self):
        # A busy daemon (a first sync on an older machine) answered in 2.4 s; the tray gave up at 1.2 s and showed
        # the error icon, though nothing was wrong
        self.assertGreaterEqual(tray.STATUS_TIMEOUT, 5)
        ind = self.poll(status())
        ind.status_item.set_label.assert_called_with("Up to date")
        for _ in range(tray.UNREACHABLE_AFTER - 1):
            ind.status_item.set_label.reset_mock()
            self.poll_again(ind, TimeoutError("timed out"))
            ind.status_item.set_label.assert_not_called()
            ind.indicator.set_icon_full.assert_called_with("protondrive-tray-idle", "Up to date")
        self.poll_again(ind, TimeoutError("timed out"))
        ind.status_item.set_label.assert_called_with("Can't reach Proton Drive's background service")
        # An answer again: back to normal, and the count starts over
        self.poll_again(ind, status())
        ind.status_item.set_label.assert_called_with("Up to date")
        ind.status_item.set_label.reset_mock()
        self.poll_again(ind, TimeoutError("timed out"))
        ind.status_item.set_label.assert_not_called()


class StatusStreamTest(unittest.TestCase):
    """follow_status: each status the daemon's stream sends is shown; nothing is asked on a timer."""

    def follow(self, connections):
        """connections: what each connect gives, lines or an exception; it stops once they are used up."""
        shown, missed, slept = [], [], []
        pending = list(connections)

        def connect():
            answer = pending.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return iter(answer)

        tray.follow_status(shown.append, lambda: missed.append(len(shown)), stop=lambda: not pending,
                           connect=connect, sleep=slept.append)
        return shown, missed, slept

    def test_each_line_is_a_status_shown(self):
        shown, missed, _slept = self.follow([[json.dumps(status()) + "\n", json.dumps(status(state="syncing")) + "\n"]])
        self.assertEqual([s["state"] for s in shown], ["idle", "syncing"])
        self.assertEqual(missed, [2])  # The stream's end counts as a missed answer: the daemon may be gone

    def test_an_unreachable_daemon_is_tried_again_ever_later_and_counted_missed(self):
        refused = OSError("connection refused")
        shown, missed, slept = self.follow([refused, refused, refused, [json.dumps(status()) + "\n"], refused])
        self.assertEqual(missed, [0, 0, 0, 1, 1])
        self.assertEqual(slept, [1, 2, 4, 1, 2])  # Connected again: the wait starts over
        self.assertEqual(len(shown), 1)

    def test_the_tray_follows_the_stream_instead_of_a_timer(self):
        tray.GLib.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"), \
                mock.patch.object(tray.threading, "Thread") as thread:
            tray.ProtonDriveTrayIndicator()
        thread.assert_called_once()
        self.assertTrue(thread.call_args.kwargs.get("daemon"))
        timers = [c for c in tray.GLib.timeout_add_seconds.call_args_list]
        self.assertEqual(timers, [])


MISSING = {"root": "/home/u/ProtonDrive", "names": ["Docs", "Photos"], "items": 9,
           "message": "Proton Drive's files are missing from ~/ProtonDrive. Nothing was deleted in Proton Drive."}


class HoldMenuTest(unittest.TestCase):
    """The hold the engine asks the user about, answered from the tray: files missing from the folder."""

    poll = PollTest.poll

    def test_the_labels(self):
        self.assertEqual(tray.FILES_DELETE_LABEL, "Delete them from Proton Drive too…")
        self.assertEqual(tray.FILES_KEEP_LABEL, "Keep them in Proton Drive (online only)")

    def test_nothing_held_shows_no_answers(self):
        ind = self.poll(status())
        for name in ("files_delete_item", "files_keep_item"):
            getattr(ind, name).set_visible.assert_called_with(False)

    def test_files_missing_shows_its_two_answers_under_the_problems_line(self):
        ind = self.poll(status(state="error", filesMissing=MISSING, lastError=MISSING["message"]))
        ind.problems_item.set_label.assert_called_with("⚠ 1 problem needs you")
        ind.problems_item.set_visible.assert_called_with(True)
        ind.files_delete_item.set_visible.assert_called_with(True)
        ind.files_keep_item.set_visible.assert_called_with(True)
        self.assertEqual(ind.files_missing, MISSING)

    def test_signed_out_or_unreachable_shows_no_answers(self):
        for answer in (status(loggedIn=False, filesMissing=MISSING), OSError("refused")):
            with mock.patch.object(tray, "UNREACHABLE_AFTER", 1):  # unreachable: missed as many times as it takes
                ind = self.poll(answer)
            for name in ("files_delete_item", "files_keep_item"):
                getattr(ind, name).set_visible.assert_called_with(False)
            self.assertIsNone(ind.files_missing)

    def test_the_confirmation_says_what_goes(self):
        title, message, button = tray.files_missing_confirmation(MISSING)
        self.assertIn("Docs", message)
        self.assertIn("Photos", message)
        self.assertIn("9", message)
        self.assertIn("trash", message.lower())
        self.assertEqual(button, "Delete from Proton Drive")

    def answer(self, handler, missing=None, confirm=True, fail=None):
        ind = mock.MagicMock()
        ind.files_missing = missing
        ind._answer = lambda path, body: tray.ProtonDriveTrayIndicator._answer(ind, path, body)
        sent = []

        def request(method, path, body=None, **_kw):
            sent.append((method, path, body))
            if fail:
                raise tray.ControlError(fail)
            return {"ok": True}

        with mock.patch.object(tray, "control_request", request), \
                mock.patch.object(tray, "confirm_destructive", return_value=confirm) as asked, \
                mock.patch.object(tray, "notify") as notify:
            handler(ind, None)
        return sent, asked, notify, ind

    def test_delete_missing_files_asks_then_posts_what_was_shown(self):
        sent, asked, _notify, ind = self.answer(tray.ProtonDriveTrayIndicator.on_files_missing_delete, missing=MISSING)
        asked.assert_called_once()
        self.assertEqual(sent, [("POST", "/sync/files-missing",
                                 {"action": "delete-in-cloud", "root": MISSING["root"], "names": MISSING["names"]})])
        ind.poll_status.assert_called()

    def test_cancelled_delete_posts_nothing(self):
        sent, asked, _n, _i = self.answer(tray.ProtonDriveTrayIndicator.on_files_missing_delete, missing=MISSING, confirm=False)
        asked.assert_called_once()
        self.assertEqual(sent, [])

    def test_keep_online_only_posts_without_asking(self):
        sent, asked, _n, _i = self.answer(tray.ProtonDriveTrayIndicator.on_files_missing_keep, missing=MISSING)
        asked.assert_not_called()
        self.assertEqual(sent, [("POST", "/sync/files-missing",
                                 {"action": "keep-online-only", "root": MISSING["root"], "names": MISSING["names"]})])

    def test_nothing_shown_posts_nothing(self):
        for handler in (tray.ProtonDriveTrayIndicator.on_files_missing_delete, tray.ProtonDriveTrayIndicator.on_files_missing_keep):
            sent, asked, _n, _i = self.answer(handler)
            self.assertEqual(sent, [])
            asked.assert_not_called()

    def test_a_refusal_is_a_notification(self):
        sent, _a, notify, ind = self.answer(tray.ProtonDriveTrayIndicator.on_files_missing_keep, missing=MISSING,
                                            fail="What is waiting has changed")
        self.assertEqual(len(sent), 1)
        notify.assert_called_once()
        self.assertIn("What is waiting has changed", notify.call_args.args[1])
        ind.poll_status.assert_called()

    def test_the_menu_wires_the_answers(self):
        tray.Gtk.MenuItem.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"):
            ind = tray.ProtonDriveTrayIndicator()
        ind.files_delete_item.connect.assert_any_call("activate", ind.on_files_missing_delete)
        ind.files_keep_item.connect.assert_any_call("activate", ind.on_files_missing_keep)
        for item in (ind.files_delete_item, ind.files_keep_item):
            item.set_no_show_all.assert_called_with(True)



class ConfirmTest(unittest.TestCase):
    def test_the_dialog_has_a_destructive_button_and_cancel_by_default(self):
        dialog = mock.MagicMock()
        button = mock.MagicMock()
        dialog.add_button.side_effect = lambda label, response: button if response == tray.Gtk.ResponseType.ACCEPT else mock.MagicMock()
        dialog.run.return_value = tray.Gtk.ResponseType.ACCEPT
        with mock.patch.object(tray.Gtk, "MessageDialog", return_value=dialog):
            self.assertTrue(tray.confirm_destructive("Delete?", "These go", "Delete from Proton Drive"))
        button.get_style_context.return_value.add_class.assert_called_with("destructive-action")
        dialog.set_default_response.assert_called_with(tray.Gtk.ResponseType.CANCEL)
        dialog.destroy.assert_called()
        dialog.run.return_value = tray.Gtk.ResponseType.CANCEL
        with mock.patch.object(tray.Gtk, "MessageDialog", return_value=dialog):
            self.assertFalse(tray.confirm_destructive("Delete?", "These go", "Delete from Proton Drive"))


NOW = datetime.datetime(2026, 11, 4, 10, 30)  # a Wednesday, local time


def ms(dt):
    return int(dt.timestamp() * 1000)


class PausedLineTest(unittest.TestCase):
    """#205: how long a pause lasts, in local time: a time today, tomorrow, or on a later day; no time is just Paused."""

    def test_no_time(self):
        self.assertEqual(tray.paused_line(None, NOW), "Paused")
        # A time no clock can show (a corrupt stored value) is just "Paused", never an error that reads as offline
        self.assertEqual(tray.paused_line(10 ** 18, NOW), "Paused")

    def test_today(self):
        self.assertEqual(tray.paused_line(ms(datetime.datetime(2026, 11, 4, 15, 0)), NOW), "Paused until 15:00")
        self.assertEqual(tray.paused_line(ms(datetime.datetime(2026, 11, 4, 23, 59)), NOW), "Paused until 23:59")

    def test_tomorrow(self):
        self.assertEqual(tray.paused_line(ms(datetime.datetime(2026, 11, 5, 8, 0)), NOW), "Paused until tomorrow 08:00")

    def test_a_later_day_by_its_weekday(self):
        self.assertEqual(tray.paused_line(ms(datetime.datetime(2026, 11, 9, 8, 0)), NOW), "Paused until Mon 08:00")
        self.assertEqual(tray.paused_line(ms(datetime.datetime(2026, 11, 6, 7, 5)), NOW), "Paused until Fri 07:05")

    def test_the_status_line_uses_it(self):
        until = ms(datetime.datetime(2026, 11, 4, 15, 0))
        self.assertEqual(
            tray.status_line(status(state="paused", settings={"paused": True, "pausedUntil": until}), now=NOW),
            ("Paused until 15:00", "protondrive-tray-paused"),
        )
        self.assertEqual(tray.status_line(status(settings={"paused": True, "pausedUntil": None}), now=NOW)[0], "Paused")
        # A time that is not a number is no time
        self.assertEqual(tray.status_line(status(settings={"paused": True, "pausedUntil": "soon"}), now=NOW)[0], "Paused")


class PauseChoicesTest(unittest.TestCase):
    """#205: Pause Sync is a submenu of three choices while not paused; each posts /api/pause with its time."""

    def test_tomorrow_at_eight(self):
        self.assertEqual(tray.tomorrow_at_eight(NOW), ms(datetime.datetime(2026, 11, 5, 8, 0)))
        # Just after midnight it is still the next day's morning, not the same day's
        self.assertEqual(tray.tomorrow_at_eight(datetime.datetime(2026, 11, 4, 0, 10)), ms(datetime.datetime(2026, 11, 5, 8, 0)))
        # The last day of a month
        self.assertEqual(tray.tomorrow_at_eight(datetime.datetime(2026, 11, 30, 22, 0)), ms(datetime.datetime(2026, 12, 1, 8, 0)))

    def test_bodies(self):
        self.assertEqual(tray.pause_body("hour", NOW), {"paused": True, "until": ms(NOW) + 3_600_000})
        self.assertEqual(tray.pause_body("tomorrow", NOW), {"paused": True, "until": ms(datetime.datetime(2026, 11, 5, 8, 0))})
        self.assertEqual(tray.pause_body("resume", NOW), {"paused": True})

    def test_the_menu_has_the_choices_under_pause_and_a_hidden_resume(self):
        tray.Gtk.MenuItem.reset_mock()
        with mock.patch.object(tray.ProtonDriveTrayIndicator, "poll_status"):
            indicator = tray.ProtonDriveTrayIndicator()
        self.assertEqual([label for label, _ in tray.PAUSE_CHOICES], ["For 1 hour", "Until tomorrow", "Until I resume"])
        indicator.pause_item.set_submenu.assert_called()
        indicator.resume_item.set_no_show_all.assert_called_with(True)
        indicator.resume_item.connect.assert_any_call("activate", indicator.on_resume)

    def posted(self, action):
        sent = []

        def urlopen(req, timeout=None):
            sent.append((req.full_url, req.get_method(), json.loads(req.data.decode())))
            return mock.MagicMock()

        indicator = mock.MagicMock()
        indicator._post_pause = lambda body: tray.ProtonDriveTrayIndicator._post_pause(indicator, body)
        with mock.patch.object(tray.urllib.request, "urlopen", urlopen):
            action(indicator)
        indicator.poll_status.assert_called()
        return sent

    def test_each_choice_posts_its_body(self):
        for choice in ("hour", "tomorrow", "resume"):
            with mock.patch.object(tray, "pause_body", return_value={"paused": True, "choice": choice}) as body:
                sent = self.posted(lambda ind: tray.ProtonDriveTrayIndicator.on_pause_choice(ind, None, choice))
            self.assertEqual(body.call_args.args[0], choice)
            self.assertEqual(sent, [(f"{tray.DAEMON_URL}/api/pause", "POST", {"paused": True, "choice": choice})])

    def test_a_choice_uses_the_time_now(self):
        fixed = mock.MagicMock(wraps=datetime.datetime)
        fixed.now.return_value = NOW
        with mock.patch.object(tray.datetime, "datetime", fixed):
            sent = self.posted(lambda ind: tray.ProtonDriveTrayIndicator.on_pause_choice(ind, None, "hour"))
        self.assertEqual(sent[0][2], {"paused": True, "until": ms(NOW) + 3_600_000})

    def test_resume_posts_paused_false(self):
        sent = self.posted(lambda ind: tray.ProtonDriveTrayIndicator.on_resume(ind, None))
        self.assertEqual(sent, [(f"{tray.DAEMON_URL}/api/pause", "POST", {"paused": False})])


class ProblemCountTest(unittest.TestCase):
    """Counted as the app's Needs attention lists them: one per conflict, one for failed files, one each for the rest."""

    def test_problem_count_counts_up_to_three_cut_short_files_then_one(self):
        # The app lists a file the disk guard cut short on its own row up to three, and one summary row above
        for held, problems in ((0, 0), (1, 1), (2, 2), (3, 3), (4, 1), (214, 1)):
            stats = {"unresolvedConflicts": 0, "errorItems": 0, "cutShortFiles": held}
            self.assertEqual(tray.problem_count(status(stats=stats)), problems, held)
        # Beside the others, and an older daemon sends none
        stats = {"unresolvedConflicts": 1, "errorItems": 2, "cutShortFiles": 2}
        self.assertEqual(tray.problem_count(status(stats=stats)), 4)
        self.assertEqual(tray.problem_count(status(stats={"unresolvedConflicts": 1})), 1)

    def test_nothing_wrong(self):
        self.assertEqual(tray.problem_count(status()), 0)

    def test_each_kind_counts(self):
        self.assertEqual(tray.problem_count(status(accountMismatch={"message": "x"})), 1)
        self.assertEqual(tray.problem_count(status(filesMissing={"root": "/x"})), 1)
        self.assertEqual(tray.problem_count(status(stats={"unresolvedConflicts": 2, "errorItems": 0})), 2)
        self.assertEqual(tray.problem_count(status(stats={"unresolvedConflicts": 0, "errorItems": 7})), 1)
        self.assertEqual(tray.problem_count(status(lastError="Disk full")), 1)

    def test_last_error_is_not_counted_when_missing_files_or_another_account_explain_it(self):
        self.assertEqual(tray.problem_count(status(filesMissing={"root": "/x"}, lastError="missing")), 1)
        self.assertEqual(tray.problem_count(status(accountMismatch={"message": "m"}, lastError="m")), 1)
        self.assertEqual(tray.problem_count(status(lastError="   ")), 0)

    def test_a_stopped_move_of_the_folder(self):
        stopped = status(vfs={"reason": "move-failed", "error": "EIO: i/o error",
                              "move": {"kind": "relocation", "from": "/a", "to": "/b", "error": "EIO: i/o error",
                                       "actions": ["move-back", "retry"]}})
        self.assertEqual(tray.problem_count(stopped), 1)
        self.assertEqual(tray.problem_lines(stopped),
                         ["Moving the Proton Drive folder stopped: EIO: i/o error. Restart Proton Drive to finish moving it."])
        self.assertEqual(tray.problem_count(status(vfs={"reason": "moving"})), 0)
        self.assertEqual(tray.problem_count(status(vfs={"reason": None})), 0)
        self.assertEqual(tray.problem_count(status(vfs=None)), 0)


if __name__ == "__main__":
    unittest.main()

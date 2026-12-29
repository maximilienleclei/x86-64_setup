#!/usr/bin/env python3
"""Tests of Choose files: what its boxes show and what Apply sends (ported from the app's choose_files.rs), its
control socket client against a fake daemon on a temporary Unix socket, and the window itself, offscreen.

Run: python3 linux/chooser/test_choose_files.py
The window tests need PyQt6 and are skipped without it.
"""
import importlib.util
import json
import os
import shutil
import socketserver
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))

spec = importlib.util.spec_from_file_location("choose_files", os.path.join(HERE, "choose_files.py"))
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)

ON, OFF, MIXED = cf.ON, cf.OFF, cf.MIXED


def folder(name, state):
    return cf.RemoteChild(name, True, None, state)


def file(name, state):
    return cf.RemoteChild(name, False, 3, state)


def drive():
    """The drive: Archive hidden (its own hide), Work partly (Work/Secret hidden), Music here, and a file."""
    c = cf.Choice(["Archive", "Work/Secret"])
    assert c.ask("")
    assert not c.ask(""), "asked once"
    c.listed("", [folder("Archive", "hidden"), folder("Music", "here"), folder("Work", "partly"), file("a.txt", "here")])
    return c


def sent(c):
    return [f"{s.action} {s.path}" for s in c.steps()]


class SelectionTest(unittest.TestCase):
    """What Apply records as this computer's selection (chosen_after)."""

    def opened(self):
        c = drive()
        assert c.ask("Work")
        c.listed("Work", [folder("Secret", "hidden"), folder("Notes", "here"), file("plan.txt", "here")])
        return c

    def test_a_ticked_folder_joins_the_selection(self):
        c = self.opened()
        c.toggle("Archive")
        self.assertEqual(cf.chosen_after(c, ["Music"]), ["Music", "Archive"])

    def test_an_unticked_folder_leaves_it_with_what_was_chosen_in_it(self):
        c = self.opened()
        c.toggle("Work")  # partly: ticked whole
        c.toggle("Work")  # then unticked
        self.assertEqual(cf.chosen_after(c, ["Music", "Work/Notes", "Work/plan.txt"]), ["Music"])

    def test_unticking_inside_a_chosen_folder_keeps_the_rest_of_it(self):
        c = self.opened()
        c.toggle("Work/Notes")
        self.assertEqual(sorted(cf.chosen_after(c, ["Music", "Work"])), ["Music", "Work/Secret", "Work/plan.txt"])

    def test_ticking_inside_a_chosen_folder_changes_nothing(self):
        c = self.opened()
        c.toggle("Work/Secret")
        self.assertEqual(cf.chosen_after(c, ["Work"]), ["Work"])

    def test_a_folder_never_opened_keeps_what_was_chosen_in_it(self):
        c = drive()
        c.toggle("Music")
        self.assertEqual(cf.chosen_after(c, ["Archive/old", "Music"]), ["Archive/old"])


    def test_a_folder_alone_is_recorded_with_a_slash_and_goes_when_ticked_or_unticked(self):
        c = self.opened()
        c.only_folder("Work")
        self.assertEqual(cf.chosen_after(c, ["Music", "Work/Notes"]), ["Music", "Work/"])
        self.assertEqual(cf.chosen_after(c, ["Music", "Work"]), ["Music", "Work/"])
        c = self.opened()
        c.toggle("Work")  # partly: ticked whole
        self.assertEqual(cf.chosen_after(c, ["Music", "Work/"]), ["Music", "Work"])
        c.toggle("Work")
        self.assertEqual(cf.chosen_after(c, ["Music", "Work/"]), ["Music"])
        # Something in it ticked again: only that, the folder shown for it
        c = self.opened()
        c.toggle("Work/Secret")
        self.assertEqual(cf.chosen_after(c, ["Work/"]), ["Work/Secret"])


class PlanTest(unittest.TestCase):
    def test_the_boxes_show_each_items_state_and_nothing_is_sent_unchanged(self):
        c = drive()
        self.assertEqual(c.tick("Archive"), OFF)
        self.assertEqual(c.tick("Music"), ON)
        self.assertEqual(c.tick("Work"), MIXED)
        self.assertEqual(c.tick("a.txt"), ON)
        self.assertEqual(c.tick(""), MIXED)
        self.assertEqual(c.steps(), [])

    def test_unticking_hides_and_ticking_a_hidden_item_unhides_and_keeps_it(self):
        c = drive()
        c.toggle("Music")
        c.toggle("Archive")
        self.assertEqual(c.tick("Music"), OFF)
        self.assertEqual(c.tick("Archive"), ON)
        self.assertEqual(sent(c), ["hide Music", "keep Archive"])
        # Back as it was: nothing to send
        c.toggle("Music")
        c.toggle("Archive")
        self.assertEqual(c.steps(), [])

    def test_what_is_not_on_this_computer_though_not_hidden_shows_so_and_ticking_it_keeps_it(self):
        c = cf.Choice([])
        self.assertTrue(c.ask(""))
        c.listed("", [folder("Films", "online"), folder("Photos", "some"), file("big.iso", "online")])
        self.assertEqual(c.tick("Films"), OFF, "online only is not on this computer")
        self.assertEqual(c.tick("Photos"), MIXED, "some of it here")
        self.assertEqual(c.steps(), [], "untouched online-only items are never hidden")
        c.toggle("Films")
        c.toggle("Photos")
        c.toggle("big.iso")
        self.assertEqual(c.tick("Photos"), ON)
        self.assertEqual(sent(c), ["pin Films", "pin Photos", "pin big.iso"])
        # Unticked instead: hidden
        c = cf.Choice([])
        self.assertTrue(c.ask(""))
        c.listed("", [folder("Films", "online"), folder("Photos", "some")])
        c.toggle("Photos")  # Mixed: ticked first
        c.toggle("Photos")
        self.assertEqual(c.tick("Photos"), OFF)
        self.assertEqual(sent(c), ["hide Photos"])

    def test_ticking_a_partly_hidden_folder_unhides_what_is_hidden_in_it_and_unticking_it_hides_it(self):
        c = drive()
        c.toggle("Work")
        self.assertEqual(c.tick("Work"), ON)
        self.assertEqual(sent(c), ["keep Work/Secret"])
        c.toggle("Work")
        self.assertEqual(c.tick("Work"), OFF)
        self.assertEqual(sent(c), ["hide Work"])

        # Listed, its hidden folder shows, and the same holds
        c = drive()
        self.assertTrue(c.ask("Work"))
        c.listed("Work", [folder("Plans", "here"), folder("Secret", "hidden")])
        self.assertEqual(c.tick("Work"), MIXED)
        self.assertEqual(c.tick("Work/Secret"), OFF)
        c.toggle("Work")
        self.assertEqual(c.tick("Work/Secret"), ON, "everything below follows")
        self.assertEqual(sent(c), ["keep Work/Secret"])

    def test_ticking_inside_a_hidden_folder_unhides_it_and_hides_the_rest_on_the_way_down(self):
        c = drive()
        self.assertTrue(c.ask("Archive"))
        c.listed("Archive", [folder("2024", "hidden"), folder("2025", "hidden"), file("notes.txt", "hidden")])
        self.assertEqual(c.tick("Archive/2025"), OFF)
        self.assertTrue(c.ask("Archive/2025"))
        c.listed("Archive/2025", [folder("Deep", "hidden"), file("old.txt", "hidden"), file("tax.pdf", "hidden")])

        c.toggle("Archive/2025/tax.pdf")
        self.assertEqual(c.tick("Archive/2025/tax.pdf"), ON)
        self.assertEqual(c.tick("Archive/2025"), MIXED)
        self.assertEqual(c.tick("Archive"), MIXED)
        self.assertEqual(
            sent(c),
            [
                "unhide Archive",
                "hide Archive/2024",
                "hide Archive/2025/Deep",
                "hide Archive/2025/old.txt",
                "hide Archive/notes.txt",
                "pin Archive/2025/tax.pdf",
            ],
        )

        # Ticking the rest of the folder too: the whole folder comes, in one pin
        c.toggle("Archive/2025/Deep")
        c.toggle("Archive/2025/old.txt")
        self.assertEqual(c.tick("Archive/2025"), ON)
        self.assertEqual(sent(c), ["unhide Archive", "hide Archive/2024", "hide Archive/notes.txt", "pin Archive/2025"])

    def test_a_folder_with_everything_in_it_unticked_stays_alone(self):
        c = drive()
        self.assertTrue(c.ask("Music"))
        c.listed("Music", [folder("Album", "here"), file("song.mp3", "here"), file("new.mp3", "online")])
        c.toggle("Music/Album")
        c.toggle("Music/song.mp3")
        self.assertEqual(c.tick("Music/new.mp3"), OFF)
        # The folder stays, half ticked: only it is here, and nothing in it is kept
        self.assertEqual(c.tick("Music"), MIXED)
        self.assertEqual(sent(c), ["hide Music/Album", "hide Music/song.mp3", "hide Music/new.mp3", "unpin Music"])
        # Unticked itself: hidden
        c.toggle("Music")  # mixed: ticked whole
        c.toggle("Music")
        self.assertEqual(c.tick("Music"), OFF)
        self.assertEqual(sent(c), ["hide Music"])

    def test_only_this_folder_brings_a_hidden_or_online_folder_here_empty(self):
        c = drive()
        self.assertTrue(c.ask("Archive"))
        c.listed("Archive", [folder("2024", "hidden"), file("notes.txt", "hidden")])
        c.only_folder("Archive")
        self.assertEqual(c.tick("Archive"), MIXED)
        self.assertEqual(c.tick("Archive/2024"), OFF)
        # What it holds hidden again once it is shown, then a pin makes it here with nothing to download, and an
        # unpin leaves what comes into it from elsewhere online-only
        self.assertEqual(sent(c), ["unhide Archive", "hide Archive/2024", "hide Archive/notes.txt", "pin Archive",
                                   "unpin Archive"])
        c = cf.Choice([])
        self.assertTrue(c.ask(""))
        c.listed("", [folder("Films", "online")])
        self.assertTrue(c.ask("Films"))
        c.listed("Films", [file("a.mkv", "online")])
        self.assertEqual(c.tick("Films"), OFF, "online only: not here")
        c.only_folder("Films")
        self.assertEqual(sent(c), ["hide Films/a.mkv", "pin Films", "unpin Films"])

    def test_a_folder_already_alone_shows_so_and_sends_nothing(self):
        c = drive()
        self.assertTrue(c.ask("Work"))
        c.listed("Work", [folder("Secret", "hidden"), file("plan.txt", "hidden")])
        self.assertEqual(c.tick("Work"), MIXED)
        self.assertEqual(c.steps(), [])

    def test_a_failed_listing_can_be_asked_again_and_a_late_answer_changes_nothing(self):
        c = drive()
        self.assertTrue(c.ask("Music"))
        c.listed("Music", None, error="Proton is unreachable")
        self.assertEqual(c.item("Music").listing, cf.FAILED)
        self.assertEqual(c.item("Music").error, "Proton is unreachable")
        self.assertTrue(c.ask("Music"))
        c.listed("Music", [file("song.mp3", "here")])
        self.assertEqual(c.item("Music").listing, cf.LISTED)
        self.assertEqual(c.item("Music").children, ["Music/song.mp3"])
        # An answer not asked for (a file, or a folder listed already) is left out
        c.listed("Music", [])
        c.listed("a.txt", [file("x", "here")])
        self.assertEqual(c.item("Music").children, ["Music/song.mp3"])
        self.assertIsNone(c.item("a.txt/x"))
        self.assertFalse(c.ask("a.txt"), "a file is never listed")

    def test_the_route_reply_reads_as_children(self):
        reply = [
            {"name": "Music", "type": "folder", "state": "partly"},
            {"name": "a.txt", "type": "file", "size": 12, "state": "hidden"},
        ]
        self.assertEqual(
            cf.parse_children({"path": "", "children": reply}),
            [folder("Music", "partly"), cf.RemoteChild("a.txt", False, 12, "hidden")],
        )
        for bad in ({}, {"children": [{"name": "x", "type": "folder", "state": "gone"}]}, {"children": [{"type": "file"}]}):
            with self.assertRaises(cf.ControlError):
                cf.parse_children(bad)

    def test_child_paths_and_containment(self):
        self.assertEqual(cf.child_path("", "a"), "a")
        self.assertEqual(cf.child_path("a/b", "c"), "a/b/c")
        self.assertIsNone(cf.parent_of(""))
        self.assertEqual(cf.parent_of("a"), "")
        self.assertEqual(cf.parent_of("a/b/c"), "a/b")
        self.assertTrue(cf.within("a/b", "a"))
        self.assertTrue(cf.within("a", "a"))
        self.assertTrue(cf.within("anything", ""))
        self.assertFalse(cf.within("ab", "a"))

    def test_what_a_step_says(self):
        self.assertEqual(cf.Step("hide", "A").going(2, 5), "Hiding A (2 of 5)…")
        self.assertEqual(cf.Step("unhide", "A").going(1, 1), "Unhiding A (1 of 1)…")
        self.assertEqual(cf.Step("pin", "A").going(3, 4), "Downloading A (3 of 4)…")
        self.assertEqual(cf.Step("pin", "A").failed("boom"), "Couldn't keep A on this computer: boom")
        self.assertEqual(cf.Step("keep", "A").going(4, 4), "Downloading A (4 of 4)…")
        self.assertEqual(cf.Step("keep", "A").failed("boom"), "Couldn't keep A on this computer: boom")
        self.assertEqual(cf.Step("hide", "A").failed("boom"), "Couldn't hide A: boom")

    def test_a_result_with_something_to_say(self):
        self.assertIsNone(cf.availability_notice({"state": "hidden", "kept": [], "refused": None}))
        self.assertEqual(cf.availability_notice({"state": "here", "kept": [], "refused": "Not safe yet"}), "Not safe yet")
        self.assertEqual(
            cf.availability_notice({"state": "x", "kept": ["Projects/app/.git", "Projects/app", "Projects"], "refused": None}),
            "1 item stays on this computer because it isn't safely in Proton Drive: Projects/app/.git",
        )
        self.assertIsNone(cf.availability_notice({"state": "x", "kept": ["a/.proton-drive-tmp-1", "a"], "refused": None}))

    def test_sizes(self):
        self.assertEqual(cf.format_bytes(12), "12 B")
        self.assertEqual(cf.format_bytes(1536), "1.5 KB")
        self.assertEqual(cf.format_bytes(3 * 1024**3), "3.0 GB")


class FakeDaemon:
    """GET /remote/children, GET /availability/hidden and POST /availability on a temporary Unix socket, as the daemon's
    controlServer answers them, from a dict of listings; records every POST."""

    def __init__(self, listings, hidden=(), fail_post=None, delay=0.0, refuse_hide=None):
        self.listings = listings
        self.refuse_hide = refuse_hide  # a path whose hide the daemon refuses (it holds what is only here)
        self.hidden = list(hidden)
        self.fail_post = fail_post  # (action, path) answered with an error
        self.delay = delay  # seconds before each answer (a change downloading, say)
        self.posts = []
        self.dir = tempfile.mkdtemp(prefix="pd-chooser-test-")
        os.chmod(self.dir, 0o700)
        self.path = os.path.join(self.dir, "control.sock")
        daemon = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def reply(self, status, body):
                time.sleep(daemon.delay)
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            def do_GET(self):
                url = urlparse(self.path)
                if url.path == "/availability/hidden":
                    return self.reply(200, {"items": [{"path": p, "state": "hidden"} for p in daemon.hidden]})
                if url.path == "/remote/children":
                    rel = parse_qs(url.query, keep_blank_values=True).get("path", [None])[0]
                    if rel is None:
                        return self.reply(400, {"error": "Missing path"})
                    if rel not in daemon.listings:
                        return self.reply(400, {"error": f"Not in Proton Drive: {rel}"})
                    return self.reply(200, {"path": rel, "children": daemon.listings[rel]})
                self.reply(404, {"error": "Not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if urlparse(self.path).path != "/availability":
                    return self.reply(404, {"error": "Not found"})
                daemon.posts.append((body["action"], body["path"]))
                if daemon.fail_post == (body["action"], body["path"]):
                    return self.reply(400, {"error": f"Not in Proton Drive: {body['path']}"})
                refused = body["action"] == "hide" and body["path"] == daemon.refuse_hide
                self.reply(200, {"state": "x", "kept": [], "refused": f"{body['path']} holds what exists only on this computer" if refused else None})

        self.server = socketserver.ThreadingUnixStreamServer(self.path, Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


TOP = [
    {"name": "Music", "type": "folder", "state": "here"},
    {"name": "a.txt", "type": "file", "size": 2048, "state": "here"},
    {"name": "Archive", "type": "folder", "state": "hidden"},
    {"name": "Films", "type": "folder", "state": "online"},
]


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.daemon = FakeDaemon({"": TOP, "Archive/Old & new": []}, hidden=["Archive"])
        self.client = cf.ControlClient(self.daemon.path)

    def tearDown(self):
        self.daemon.close()

    def test_lists_a_folder_and_what_is_hidden(self):
        self.assertEqual(self.client.children("")[0], cf.RemoteChild("Music", True, None, "here"))
        self.assertEqual(self.client.children("Archive/Old & new"), [], "the path is quoted")
        self.assertEqual(self.client.hidden(), ["Archive"])

    def test_posts_an_availability_change(self):
        self.assertEqual(self.client.availability("Music", "hide")["state"], "x")
        self.assertEqual(self.daemon.posts, [("hide", "Music")])

    def test_a_change_is_waited_for_as_long_as_the_daemon_works_on_it(self):
        # A keep answers once all of it is downloaded, which takes any time: a change that outlasts the read limit
        # is still the daemon's to finish, never a failure that stops the rest of Apply
        self.daemon.delay = 0.5
        for limit in ("READ_TIMEOUT", "CHANGE_TIMEOUT"):  # every limit the client has had, made short
            setattr(self.client, limit, 0.1)
        self.assertEqual(self.client.availability("Music", "keep")["state"], "x")
        with self.assertRaises(cf.ControlError, msg="a read still has its limit"):
            self.client.hidden()

    def test_an_error_reply_is_the_daemons_message(self):
        with self.assertRaises(cf.ControlError) as err:
            self.client.children("Nope")
        self.assertEqual(str(err.exception), "Not in Proton Drive: Nope")

    def test_no_daemon_is_unreachable(self):
        client = cf.ControlClient(os.path.join(self.daemon.dir, "missing.sock"))
        with self.assertRaises(cf.Unreachable):
            client.hidden()

    def test_never_connects_through_a_folder_others_can_write(self):
        os.chmod(self.daemon.dir, 0o777)
        try:
            with self.assertRaises(cf.Unreachable) as err:
                self.client.hidden()
            self.assertIn("isn't private to you", str(err.exception))
        finally:
            os.chmod(self.daemon.dir, 0o700)

    def test_the_socket_path_follows_the_daemons_rule(self):
        self.assertEqual(cf.control_socket_path({"XDG_RUNTIME_DIR": "/run/user/7"}), "/run/user/7/protondrive/control.sock")
        self.assertEqual(cf.control_socket_path({"TMPDIR": "/var/tmp/"}, uid=7), "/var/tmp/protondrive-7/control.sock")
        self.assertEqual(cf.control_socket_path({}, uid=7), "/tmp/protondrive-7/control.sock")


try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    HAVE_QT = True
except ImportError:
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed")
class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Apply writes the machine's selection: never the real one (a run on a machine, as its user, once
        # replaced its list with this file's, and the machine then hid everything else)
        self.chosen = tempfile.TemporaryDirectory()
        self.real_list = cf.CHOSEN_LIST
        cf.CHOSEN_LIST = os.path.join(self.chosen.name, "selection")
        # Nor a real desktop notification
        self.notified = []
        self.real_notify = cf.notify
        cf.notify = lambda title, body: self.notified.append((title, body))

    def tearDown(self):
        cf.notify = self.real_notify
        cf.CHOSEN_LIST = self.real_list
        self.chosen.cleanup()

    def wait(self, condition, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        self.fail("timed out")

    def open(self, daemon, release=None):
        window = cf.ChooseFilesWindow(cf.ControlClient(daemon.path), release=release)
        self.finished = []
        window.done.connect(lambda: self.finished.append(True))
        window.show()
        self.addCleanup(window.close)
        return window

    def rows(self, parent):
        return [parent.child(i) for i in range(parent.childCount())]

    def test_builds_the_tree_toggles_and_applies_in_order(self):
        daemon = FakeDaemon(
            {"": TOP, "Archive": [{"name": "keep.txt", "type": "file", "size": 5, "state": "hidden"},
                                  {"name": "skip.txt", "type": "file", "size": 5, "state": "hidden"}]},
            hidden=["Archive"],
        )
        self.addCleanup(daemon.close)
        w = self.open(daemon)
        self.assertEqual(w.windowTitle(), "Choose files — Proton Drive")
        root = w.tree.invisibleRootItem()
        self.wait(lambda: root.childCount() == 4)
        # Folders first, then files; sizes shown; boxes from the states
        self.assertEqual([r.text(0) for r in self.rows(root)], ["Archive", "Films", "Music", "a.txt"])
        archive, films, music, a_txt = self.rows(root)
        self.assertEqual(a_txt.text(1), "2.0 KB")
        self.assertEqual(archive.checkState(0), Qt.CheckState.Unchecked)
        self.assertEqual(films.checkState(0), Qt.CheckState.Unchecked)
        self.assertEqual(music.checkState(0), Qt.CheckState.Checked)

        # Opening the hidden folder lists it
        archive.setExpanded(True)
        self.wait(lambda: [r.text(0) for r in self.rows(archive)] == ["keep.txt", "skip.txt"])
        keep = archive.child(0)
        # A click on the box: tick keep.txt; the folder above shows mixed
        keep.setCheckState(0, Qt.CheckState.Checked)
        self.assertEqual(keep.checkState(0), Qt.CheckState.Checked)
        self.assertEqual(archive.checkState(0), Qt.CheckState.PartiallyChecked)
        # Untick Music
        music.setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(daemon.posts, [], "nothing is sent before Apply")

        w.apply_button.click()
        self.wait(lambda: self.finished)
        self.assertEqual(
            daemon.posts,
            # In the order the daemon listed them, unhides first, then hides, then pins
            [("unhide", "Archive"), ("hide", "Music"), ("hide", "Archive/skip.txt"), ("pin", "Archive/keep.txt")],
        )

    def test_a_right_click_on_a_folder_lists_it_then_applies_it_alone(self):
        daemon = FakeDaemon(
            {"": TOP, "Archive": [{"name": "old", "type": "folder", "state": "hidden"},
                                  {"name": "notes.txt", "type": "file", "size": 5, "state": "hidden"}]},
            hidden=["Archive"],
        )
        self.addCleanup(daemon.close)
        w = self.open(daemon)
        root = w.tree.invisibleRootItem()
        self.wait(lambda: root.childCount() == 4)
        archive = w.rows["Archive"]
        def right_click(path):
            w.tree.customContextMenuRequested.emit(w.tree.visualItemRect(w.rows[path]).center())

        right_click("a.txt")
        self.assertEqual(w.choice.explicit, {}, "a file is left as it was")
        right_click("Archive")  # Never opened: it is listed first
        w.apply_button.click()  # Too early: it waits for the listing
        self.assertEqual(daemon.posts, [])
        self.wait(lambda: archive.childCount() == 2 and archive.checkState(0) == Qt.CheckState.PartiallyChecked)
        self.assertEqual([r.checkState(0) for r in self.rows(archive)], [Qt.CheckState.Unchecked] * 2)
        w.apply_button.click()
        self.wait(lambda: self.finished)
        self.assertEqual(daemon.posts, [("unhide", "Archive"), ("hide", "Archive/old"), ("hide", "Archive/notes.txt"),
                                        ("pin", "Archive"), ("unpin", "Archive")])
        self.assertEqual(cf.read_list(cf.CHOSEN_LIST), ["Archive/"])

    def test_a_folder_alone_with_a_hide_refused_in_it_is_not_pinned(self):
        daemon = FakeDaemon(
            {"": TOP, "Films": [{"name": "mine", "type": "folder", "state": "online"}]},
            refuse_hide="Films/mine",
        )
        self.addCleanup(daemon.close)
        w = self.open(daemon)
        self.wait(lambda: w.tree.invisibleRootItem().childCount() == 4)
        w.only_folder("Films")
        self.wait(lambda: w.choice.alone("Films"))
        w.apply_button.click()
        self.wait(lambda: self.finished)
        self.assertEqual(daemon.posts, [("hide", "Films/mine"), ("unpin", "Films")])
        self.assertTrue(self.notified, "the refusal is said")

    def test_a_failed_step_stops_and_says_so(self):
        daemon = FakeDaemon({"": TOP}, hidden=["Archive"], fail_post=("hide", "Music"))
        self.addCleanup(daemon.close)
        w = self.open(daemon)
        root = w.tree.invisibleRootItem()
        self.wait(lambda: root.childCount() == 4)
        archive, _films, music, a_txt = self.rows(root)
        music.setCheckState(0, Qt.CheckState.Unchecked)
        a_txt.setCheckState(0, Qt.CheckState.Unchecked)
        w.apply_button.click()
        self.wait(lambda: self.finished)
        self.assertEqual(daemon.posts, [("hide", "Music")], "the rest is not sent")
        # The window is gone by then: it is said in a notification
        self.assertEqual(self.notified, [("Choose files — Proton Drive",
                                          "Couldn't hide Music: Not in Proton Drive: Music The rest wasn't changed.")])
        self.assertFalse(w.isVisible())
        # Recorded all the same: the next time the selection is applied, it is tried again
        self.assertEqual(cf.read_list(cf.CHOSEN_LIST), [])

    def test_apply_hides_the_window_and_sends_the_rest_in_the_background(self):
        # A keep answers once all of it is downloaded (minutes): the window goes at once, and the changes are sent
        # meanwhile. Choose files can be opened again (the one-window lock is let go of).
        daemon = FakeDaemon({"": TOP}, hidden=["Archive"])
        self.addCleanup(daemon.close)
        released = []
        w = self.open(daemon, release=lambda: released.append(True))
        root = w.tree.invisibleRootItem()
        self.wait(lambda: root.childCount() == 4)
        archive = root.child(0)
        archive.setCheckState(0, Qt.CheckState.Checked)
        daemon.delay = 0.3
        w.apply_button.click()
        self.assertFalse(w.isVisible(), "hidden before the daemon answers")
        self.assertEqual(released, [True])
        # Recorded before anything is sent: applying the selection meanwhile (at login, say) never undoes what is
        # under way (the hourly run hid a folder while its keep was still downloading)
        self.assertEqual(cf.read_list(cf.CHOSEN_LIST), ["Archive"])
        self.assertEqual(self.finished, [])
        self.wait(lambda: self.finished)
        self.assertEqual(daemon.posts, [("keep", "Archive")])
        self.assertEqual(self.notified, [])

    def test_cancel_sends_nothing_and_a_failed_listing_is_retried_on_reopening(self):
        daemon = FakeDaemon({"": TOP}, hidden=["Archive"])
        self.addCleanup(daemon.close)
        w = self.open(daemon)
        root = w.tree.invisibleRootItem()
        self.wait(lambda: root.childCount() == 4)
        music = root.child(2)
        music.setExpanded(True)
        self.wait(lambda: music.childCount() == 1 and music.child(0).text(0).startswith("Couldn't list"))
        daemon.listings["Music"] = [{"name": "song.mp3", "type": "file", "size": 1, "state": "here"}]
        music.setExpanded(False)
        music.setExpanded(True)
        self.wait(lambda: music.childCount() == 1 and music.child(0).text(0) == "song.mp3")
        music.setCheckState(0, Qt.CheckState.Unchecked)
        w.cancel_button.click()
        self.assertFalse(w.isVisible())
        time.sleep(0.05)
        self.assertEqual(daemon.posts, [])

    def test_an_unreachable_daemon_is_said_in_the_window(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        w = cf.ChooseFilesWindow(cf.ControlClient(os.path.join(d, "control.sock")))
        w.show()
        self.addCleanup(w.close)
        self.wait(lambda: "Can't reach" in w.message.text())
        self.assertFalse(w.apply_button.isEnabled())



class NotifyTest(unittest.TestCase):
    def test_notify_send_gets_dashdash_and_only_the_body_is_markup_escaped(self):
        """"--" ends notify-send's options, so a name that starts with "-" is text; the body is markup, the title isn't."""
        from unittest import mock

        with mock.patch.object(cf.subprocess, "Popen") as popen:
            cf.notify("Tom & Jerry <b>", "-h & <i>x</i>")
        argv = popen.call_args.args[0]
        self.assertEqual(argv[0], "notify-send")
        self.assertEqual(argv[-3:], ["--", "Tom & Jerry <b>", "-h &amp; &lt;i&gt;x&lt;/i&gt;"])
        self.assertEqual(argv.index("--"), len(argv) - 3)


class DesktopEntryTest(unittest.TestCase):
    """The window's desktop file name names a hidden desktop entry installed with it: KDE takes the window's icon and
    name from it, and Qt registers the app with the desktop portal by it (without one: "App info not found")."""

    def test_the_desktop_file_name_has_a_hidden_entry_beside_the_window(self):
        from configparser import ConfigParser

        path = os.path.join(HERE, f"{cf.DESKTOP_FILE_NAME}.desktop")
        self.assertTrue(os.path.isfile(path), path)
        entry = ConfigParser(interpolation=None)
        entry.optionxform = str
        entry.read(path, encoding="utf-8")
        e = entry["Desktop Entry"]
        self.assertEqual(e["Type"], "Application")
        self.assertEqual(e["NoDisplay"], "true")  # never in the menu: the tray opens it
        self.assertEqual(e["Exec"], "/usr/share/proton_drive/choose_files.py")
        icon = os.path.join(HERE, "..", "..", "assets", "app-icon", "hicolor", "128x128", "apps", f"{e['Icon']}.png")
        self.assertTrue(os.path.isfile(icon), icon)
        self.assertTrue(e["Name"])


if __name__ == "__main__":
    unittest.main()


class GitCheckoutsTest(unittest.TestCase):
    def test_what_came_here_gets_its_git_back_now(self):
        from unittest import mock
        with mock.patch.object(cf.subprocess, "run") as run:
            cf.restore_git_checkouts()
        self.assertEqual(run.call_args.args[0],
                         ["systemctl", "--user", "start", "--no-block", "x86-64-setup-git-checkouts.service"])
        self.assertFalse(run.call_args.kwargs["check"], "a machine without the service still applies")


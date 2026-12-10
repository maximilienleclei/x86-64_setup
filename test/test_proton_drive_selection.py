"""config/app/Proton Drive/system/proton_drive_ready.py: the selective sync by inclusion, on a fake drive."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location(
    "proton_drive_ready", _ROOT / "config/app/Proton Drive/system/proton_drive_ready.py")
ready = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ready)

LIBRARY = "consume/play/digital/content"
DRIVE = {
    "": [("consume", True), ("exist", True), ("produce", True), ("Travels", False), ("backup", True)],
    "consume": [("play", True), ("watch", True), ("listen", True)],
    "consume/play": [("digital", True)],
    "consume/play/digital": [("RetroArch", True), ("games.tsv", False), ("content", True)],
    f"{LIBRARY}": [("19941203 PlayStation", True), ("19890421 Game Boy", True)],
    f"{LIBRARY}/19941203 PlayStation": [("Game A", True), ("Game B", True)],
    f"{LIBRARY}/19890421 Game Boy": [("Game C.gb", False)],
    "consume/watch": [("content", True), ("Jellyfin", True)],
    "produce": [("x86-64_setup", True), ("neo_together", True), ("company", True), ("[Archived]", True)],
    "produce/[Archived]": [("old", True)],
    "produce/x86-64_setup": [(".git", True), ("build.py", False), ("backup", True)],
}
LISTED = [f"{LIBRARY}/*"]


def run(includes, hidden=(), flags=None, listed=LISTED):
    calls = []
    selection = ready.Selection(
        includes, listed, children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(hidden),
        flags=dict(flags or {}), ignore_now=["pattern of a first sync"],
        hide=lambda p: calls.append(("hide", p)), unhide=lambda p: calls.append(("unhide", p)),
        pin=lambda p: calls.append(("pin", p)), keep=lambda p: calls.append(("keep", p)),
        unpin=lambda p: calls.append(("unpin", p)),
        ignore=lambda patterns: calls.append(("ignore", tuple(patterns))))
    selection.apply()
    return calls, selection


class SelectionTests(unittest.TestCase):
    def test_only_what_is_included_is_kept_and_nothing_is_hidden(self) -> None:
        calls, selection = run(["produce/x86-64_setup", "produce/neo_together"], listed=[])
        # The drive stops being kept, first: what comes from elsewhere stays online-only, and nothing here goes
        self.assertEqual(calls[0], ("unpin", ""))
        self.assertEqual(sorted(p for what, p in calls if what == "pin"), ["produce/neo_together", "produce/x86-64_setup"])
        self.assertFalse([c for c in calls if c[0] not in ("unpin", "pin")])
        self.assertFalse(ready.kept("produce/company", selection.flags))
        self.assertFalse(ready.kept("Travels", selection.flags))
        self.assertTrue(ready.kept("produce/x86-64_setup/build.py", selection.flags))

    def test_what_is_left_out_stops_being_kept_with_the_marks_inside_it(self) -> None:
        calls, selection = run(["produce/x86-64_setup"], listed=[],
                               flags={"": False, "produce": True, "exist": True, "exist/deep": True})
        self.assertIn(("unpin", "produce"), calls)  # Above what is kept: its other items stay online-only
        self.assertIn(("unpin", "exist"), calls)
        self.assertIn(("unpin", "exist/deep"), calls)
        self.assertIn(("pin", "produce/x86-64_setup"), calls)
        self.assertNotIn(("unpin", ""), calls)  # Not kept already
        self.assertFalse([c for c in calls if c[0] == "hide"])
        self.assertTrue(ready.kept("produce/x86-64_setup", selection.flags))

    def test_what_is_hidden_stays_hidden(self) -> None:
        calls, _ = run(["produce/x86-64_setup"], hidden=["produce/company", "consume"], listed=[],
                       flags={"": False})
        self.assertFalse([c for c in calls if c[1].startswith(("produce/company", "consume"))])

    def test_any_failure_stops(self) -> None:
        def unpin(path):
            raise RuntimeError("proton_drive unpin: daemon not running")

        selection = ready.Selection(
            ["produce/x86-64_setup"], [], children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(),
            flags={}, ignore_now=[], unpin=unpin, ignore=lambda patterns: None)
        with self.assertRaises(RuntimeError):
            selection.apply()

    def test_ignored_folders_are_never_touched(self) -> None:
        calls, _ = run(["produce/x86-64_setup"])
        self.assertFalse([p for _, p in calls if p.startswith("produce/x86-64_setup/backup") or ".git" in p])

    def test_only_the_backup_folder_is_ignored_not_its_name(self) -> None:
        self.assertTrue(ready.ignored("produce/x86-64_setup/backup"))
        self.assertFalse(ready.ignored("backup"))

    def test_a_catalogue_keeps_only_the_games_included(self) -> None:
        game = f"{LIBRARY}/19941203 PlayStation/Game A"
        calls, selection = run(["consume/play", game])
        self.assertFalse([c for c in calls if c[0] == "hide"])
        self.assertTrue(ready.kept(game, selection.flags))
        for out in (f"{LIBRARY}/19941203 PlayStation/Game B", f"{LIBRARY}/19890421 Game Boy/Game C.gb",
                    "consume/listen", "produce"):
            self.assertFalse(ready.kept(out, selection.flags), out)
        # A platform folder isn't kept (a new game there stays online-only), though consume/play is
        for platform in ("19941203 PlayStation", "19890421 Game Boy"):
            self.assertIn(("unpin", f"{LIBRARY}/{platform}"), calls)

    def test_a_catalogue_is_listed_on_a_machine_that_includes_nothing_around_it(self) -> None:
        # The Deck: RetroArch included, the library listed for Digital Play Interface, no game kept
        calls, selection = run(["produce/x86-64_setup", "consume/play/digital/app/RetroArch"])
        self.assertFalse([c for c in calls if c[0] == "hide"])
        for out in ("consume/watch", "consume/listen", "consume/play/digital/games.tsv",
                    f"{LIBRARY}/19941203 PlayStation/Game A", f"{LIBRARY}/19890421 Game Boy/Game C.gb"):
            self.assertFalse(ready.kept(out, selection.flags), out)

    def test_a_kept_game_comes_back_and_is_kept(self) -> None:
        game = f"{LIBRARY}/19941203 PlayStation/Game A"
        calls, selection = run(["consume/play", game], hidden=[game, f"{LIBRARY}/19941203 PlayStation/Game B"],
                               flags={game: False})
        # Unhidden and kept at once, in one call
        self.assertIn(("keep", game), calls)
        self.assertFalse([c for c in calls if c[1] == game and c[0] != "keep"])
        self.assertNotIn(game, selection.hidden)
        self.assertTrue(selection.flags[game])

    def test_a_hidden_folder_is_shown_without_downloading_the_rest(self) -> None:
        calls, _ = run(["consume/listen"], hidden=["consume", "exist", "produce", "Travels"], listed=[])
        self.assertEqual(calls[0], ("unpin", ""))  # Before anything is shown: nothing shown inherits a keep
        unhide = calls.index(("unhide", "consume"))
        ignore = calls[unhide - 1]
        self.assertEqual(ignore[0], "ignore")
        # What else consume holds is ignored before it is shown, on top of the list in place
        self.assertEqual(ignore[1][0], "pattern of a first sync")
        self.assertIn("consume/play/**", ignore[1])
        self.assertIn("consume/watch", ignore[1])
        self.assertEqual(calls[unhide + 1:unhide + 3], [("hide", "consume/play"), ("hide", "consume/watch")])
        self.assertEqual(calls[unhide + 3], ("ignore", ("pattern of a first sync",)))

    def test_what_is_hidden_inside_an_included_folder_comes_back(self) -> None:
        calls, _ = run(["produce"], hidden=["produce/[Archived]/old", "consume", "exist", "Travels"],
                       flags={"produce/company": False})
        # Kept, not only unhidden: inside a kept folder, the client leaves what it unhides online-only
        self.assertIn(("keep", "produce/[Archived]/old"), calls)
        self.assertNotIn(("unhide", "produce/[Archived]/old"), calls)
        self.assertIn(("pin", "produce/company"), calls)

    def test_applied_twice_nothing_changes(self) -> None:
        includes = ["consume/play", f"{LIBRARY}/19941203 PlayStation/Game A", "produce/x86-64_setup"]
        _, first = run(includes)
        calls, _ = run(includes, hidden=first.hidden, flags=first.flags)
        self.assertEqual(calls, [])

    def test_a_folder_alone_is_shown_and_nothing_in_it_is_kept(self) -> None:
        # "consume/watch/" (Choose files: the folder ticked, all it holds unticked)
        calls, selection = run(["consume/watch/"], listed=[], flags={"consume/watch": True})
        self.assertIn(("unpin", "consume/watch"), calls)  # What comes into it from elsewhere stays online-only
        self.assertFalse([c for c in calls if c[0] in ("hide", "pin", "keep")])
        self.assertFalse(ready.kept("consume/watch/content", selection.flags))

    def test_a_hidden_folder_alone_comes_back_empty(self) -> None:
        # Hidden with the folder above it: shown with it, what it holds hidden in turn, then made here (a pin, with
        # nothing left in it to download) and no longer kept
        calls, selection = run(["consume/watch/"], hidden=["consume"], listed=[])
        unhide = calls.index(("unhide", "consume"))
        self.assertEqual(calls[unhide + 1:unhide + 3], [("hide", "consume/play"), ("hide", "consume/listen")])
        watch = calls.index(("hide", "consume/watch/content"))
        self.assertEqual(calls[watch:watch + 4], [
            ("hide", "consume/watch/content"), ("hide", "consume/watch/Jellyfin"),
            ("pin", "consume/watch"), ("unpin", "consume/watch")])
        self.assertFalse(ready.kept("consume/watch", selection.flags))
        # Hidden by its own hide: the same, what it holds ignored meanwhile
        calls, _ = run(["consume/watch/"], hidden=["consume/watch"], listed=[], flags={"": False})
        watch = calls.index(("unhide", "consume/watch"))
        self.assertEqual(calls[watch - 1][0], "ignore")
        self.assertEqual(calls[watch + 1:watch + 6], [
            ("hide", "consume/watch/content"), ("hide", "consume/watch/Jellyfin"),
            ("ignore", ("pattern of a first sync",)), ("pin", "consume/watch"), ("unpin", "consume/watch")])
        # Applied again: nothing to do
        _, first = run(["consume/watch/"], hidden=["consume"], listed=[])
        calls, _ = run(["consume/watch/"], hidden=first.hidden, flags=first.flags, listed=[])
        self.assertEqual(calls, [])

    def test_a_folder_alone_with_something_included_in_it_is_only_shown(self) -> None:
        calls, _ = run(["consume/watch/", "consume/watch/Jellyfin"], hidden=["consume"], listed=[])
        self.assertNotIn(("pin", "consume/watch"), calls)
        self.assertIn(("pin", "consume/watch/Jellyfin"), calls)

    def test_a_folder_alone_is_read_from_the_selection_and_follows_a_move(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            chosen = Path(folder) / "selection"
            chosen.write_text("produce/x86-64_setup\nconsume/watch/\n/exist//\n")
            self.assertEqual(ready.read_lines(chosen), ["produce/x86-64_setup", "consume/watch/", "exist/"])
        self.assertEqual(ready.moved(["consume/watch/Jellyfin/"]), ["consume/app/Jellyfin/"])

    def test_the_games_kept_under_the_exclusions_carry_over(self) -> None:
        hidden = {f"{LIBRARY}/19941203 PlayStation/Game B", "consume/watch/content"}
        found = ready.kept_games_from_before(LISTED, hidden, lambda folder: DRIVE.get(folder, []))
        self.assertEqual(sorted(found), [f"{LIBRARY}/19890421 Game Boy/Game C.gb",
                                         f"{LIBRARY}/19941203 PlayStation/Game A"])

    def test_the_choices_are_where_choose_files_and_digital_play_interface_write_them(self) -> None:
        spec = importlib.util.spec_from_file_location("dpi_paths", _ROOT / "config/app/Digital Play Interface/paths.py")
        dpi_paths = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dpi_paths)
        self.assertEqual(ready.CHOSEN, dpi_paths.PROTON_DRIVE_CHOSEN)
        spec = importlib.util.spec_from_file_location(
            "choose_files", _ROOT / "config/app/Proton Drive/linux/chooser/choose_files.py")
        chooser = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(chooser)
        self.assertEqual(Path(chooser.CHOSEN_LIST), ready.CHOSEN)

    def test_patterns_match_level_by_level(self) -> None:
        self.assertTrue(ready.matches(f"{LIBRARY}/19941203 PlayStation", f"{LIBRARY}/*"))
        self.assertFalse(ready.matches(f"{LIBRARY}/19941203 PlayStation/Game A", f"{LIBRARY}/*"))
        self.assertTrue(ready.listed_below("consume/play", LISTED))
        self.assertFalse(ready.listed_below("consume/watch", LISTED))
        self.assertEqual(ready.glob_escape("produce/[Archived]"), "produce/\\[Archived\\]")


if __name__ == "__main__":
    unittest.main()


class MovedFolderTests(unittest.TestCase):
    def test_a_moved_folder_and_paths_in_it_are_named_where_they_are_now(self) -> None:
        self.assertEqual(
            ready.moved(["consume/play/digital/RetroArch", "consume/qBittorrent/desktop",
                         "consume/play/digital/RetroArchive", "produce/x86-64_setup"]),
            ["consume/play/digital/app/RetroArch", "consume/app/qBittorrent/desktop",
             "consume/play/digital/RetroArchive", "produce/x86-64_setup"],
        )

    def test_old_and_new_paths_together_become_one(self) -> None:
        self.assertEqual(
            ready.moved(["consume/watch/Jellyfin", "consume/app/Jellyfin"]), ["consume/app/Jellyfin"]
        )


class HomeLayoutTests(unittest.TestCase):
    """Proton Drive's folder is the home: what the selection does about it."""

    def test_folder_star_is_every_entry_of_the_folder_as_proton_drive_lists_it(self) -> None:
        calls, selection = run([f"{LIBRARY}/19941203 PlayStation/*"])
        for game in ("Game A", "Game B"):
            self.assertTrue(ready.kept(f"{LIBRARY}/19941203 PlayStation/{game}", selection.flags), game)
        self.assertFalse(ready.kept(f"{LIBRARY}/19890421 Game Boy/Game C.gb", selection.flags))
        self.assertFalse(ready.kept(f"{LIBRARY}/19941203 PlayStation", selection.flags))  # A new game: online-only

    def test_the_old_rom_folder_is_dropped_from_a_selection(self) -> None:
        self.assertEqual(
            ready.moved(["produce/x86-64_setup", "consume#play#digital#content", "consume#play#digital#content/x/"]),
            ["produce/x86-64_setup"])

    def test_the_games_every_machine_kept_join_its_selection_once(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            listing = home / ready.EVERYWHERE
            listing.parent.mkdir(parents=True)
            listing.write_text(f"# A comment\n{LIBRARY}/19890421 Game Boy/Game C.gb\n")
            chosen, merged = home / "selection", home / "merged"
            chosen.write_text("produce/x86-64_setup\n")
            saved = ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED
            ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED = home, chosen, merged
            try:
                ready.merge_everywhere()
                self.assertEqual(ready.read_lines(chosen), ["produce/x86-64_setup", f"{LIBRARY}/19890421 Game Boy/Game C.gb"])
                # Once only: a game taken out of this machine's selection afterwards stays out
                chosen.write_text("produce/x86-64_setup\n")
                ready.merge_everywhere()
                self.assertEqual(ready.read_lines(chosen), ["produce/x86-64_setup"])
            finally:
                ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED = saved

    def test_a_machine_without_the_list_has_nothing_to_merge(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            chosen, merged = home / "selection", home / "merged"
            chosen.write_text("produce/x86-64_setup\n")
            saved = ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED
            ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED = home, chosen, merged
            try:
                ready.merge_everywhere()
                self.assertEqual(ready.read_lines(chosen), ["produce/x86-64_setup"])
                self.assertTrue(merged.exists())
            finally:
                ready.FOLDER, ready.CHOSEN, ready.EVERYWHERE_MERGED = saved

    def test_nextclouds_folder_in_produce_is_never_selected(self) -> None:
        self.assertTrue(ready.ignored(ready.NEXTCLOUD_FOLDER))
        self.assertTrue(ready.ignored(f"{ready.NEXTCLOUD_FOLDER}/notes.md"))
        self.assertIn(ready.NEXTCLOUD_FOLDER, ready.IGNORED)
        self.assertFalse(ready.ignored("produce/artificial"))

    def test_its_folder_is_the_home(self) -> None:
        self.assertEqual(ready.FOLDER, Path.home())


class GitCheckoutsAfterApplyTests(unittest.TestCase):
    """What the selection brings here gets its .git back now (config/service/git_checkouts/)."""

    def run_apply(self, changes):
        import tempfile
        from unittest import mock

        class FakeSelection:
            refused: list = []

            def __init__(self, *args, **kwargs):
                pass

            def apply(self):
                return changes

        with tempfile.TemporaryDirectory() as folder:
            chosen = Path(folder) / "selection"
            chosen.write_text("produce/x86-64_setup\n")
            with mock.patch.object(ready, "CHOSEN", chosen), \
                    mock.patch.object(ready, "OLD_KEPT_GAMES", Path(folder) / "kept"), \
                    mock.patch.object(ready, "status", return_value={}), \
                    mock.patch.object(ready, "Selection", FakeSelection), \
                    mock.patch.object(ready, "log"), \
                    mock.patch.object(ready.subprocess, "run") as run:
                ready.apply([], [])
        return [call.args[0] for call in run.call_args_list]

    def test_a_folder_kept_or_shown_here_starts_the_restore(self):
        self.assertEqual(self.run_apply([("keep", "produce/AArch64_setup")]),
                         [["systemctl", "--user", "start", "--no-block", "x86-64-setup-git-checkouts.service"]])

    def test_only_hiding_starts_nothing(self):
        self.assertEqual(self.run_apply([("hide", "produce/old")]), [])
        self.assertEqual(self.run_apply([]), [])


class OfflineAtBootTest(unittest.TestCase):
    """At boot the client can answer before the network is up: a change waits for it, a read doesn't."""

    def answers(self, *results):
        import subprocess
        from unittest import mock
        replies = [subprocess.CompletedProcess([], code, out, err) for code, out, err in results]
        return mock.patch.object(ready.subprocess, "run", side_effect=replies), \
            mock.patch.object(ready.time, "sleep"), mock.patch.object(ready, "log")

    def test_a_change_waits_until_online(self):
        offline = (1, "", f"Can't check which Proton account ...: {ready.OFFLINE}")
        run, sleep, log = self.answers(offline, offline, (0, "done", ""))
        with run as called, sleep, log:
            self.assertEqual(ready.protondrive("unpin", "/my-files/"), "done")
        self.assertEqual(called.call_count, 3)

    def test_another_refusal_still_fails(self):
        run, sleep, log = self.answers((1, "", "Not in Proton Drive"))
        with run, sleep, log, self.assertRaises(RuntimeError):
            ready.protondrive("unpin", "/my-files/x")

    def test_a_read_does_not_wait(self):
        run, sleep, log = self.answers((1, "", ready.OFFLINE))
        with run, sleep, log, self.assertRaises(RuntimeError):
            ready.protondrive("status", "--json")

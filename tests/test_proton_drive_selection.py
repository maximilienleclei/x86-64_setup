"""config/proton_drive/proton_drive_ready.py: the selective sync by inclusion, on a fake drive."""

import importlib.util
import unittest
from pathlib import Path

_ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location(
    "proton_drive_ready", _ROOT / "config/proton_drive/proton_drive_ready.py")
ready = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ready)

LIBRARY = "consume/play/digital/content"
DRIVE = {
    "": [("consume", True), ("exist", True), ("produce", True), ("Travels", False),
         ("x86-64_setup backups", True)],
    "consume": [("play", True), ("watch", True), ("listen", True)],
    "consume/play": [("digital", True)],
    "consume/play/digital": [("RetroArch", True), ("games.tsv", False), ("content", True)],
    f"{LIBRARY}": [("19941203 PlayStation", True), ("19890421 Game Boy", True)],
    f"{LIBRARY}/19941203 PlayStation": [("Game A", True), ("Game B", True)],
    f"{LIBRARY}/19890421 Game Boy": [("Game C.gb", False)],
    "consume/watch": [("content", True), ("Jellyfin", True)],
    "produce": [("x86-64_setup", True), ("neo_together", True), ("company", True), ("[Archived]", True)],
    "produce/[Archived]": [("old", True)],
    "produce/x86-64_setup": [(".git", True), ("build.py", False)],
}
LISTED = [f"{LIBRARY}/*"]


def run(includes, hidden=(), flags=None, listed=LISTED):
    calls = []
    selection = ready.Selection(
        includes, listed, children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(hidden),
        flags=dict(flags or {}), ignore_now=["pattern of a first sync"],
        hide=lambda p: calls.append(("hide", p)), unhide=lambda p: calls.append(("unhide", p)),
        pin=lambda p: calls.append(("pin", p)), keep=lambda p: calls.append(("keep", p)),
        ignore=lambda patterns: calls.append(("ignore", tuple(patterns))))
    selection.apply()
    return calls, selection


class SelectionTests(unittest.TestCase):
    def test_only_what_is_included_and_the_folders_above_it(self) -> None:
        calls, _ = run(["produce/x86-64_setup", "produce/neo_together"], listed=[])
        self.assertEqual(sorted(p for what, p in calls if what == "hide"),
                         ["Travels", "consume", "exist", "produce/[Archived]", "produce/company"])
        self.assertFalse([c for c in calls if c[0] != "hide"])  # Kept already: the drive is

    def test_a_folder_holding_what_exists_only_here_stays_and_the_rest_goes_on(self) -> None:
        def hide(path):
            if path == "produce/company":
                raise RuntimeError(f"proton_drive hide /my-files/{path}: Can't hide {path}: "
                                   f"{path}/.git {ready.LOCAL_ONLY}")
            hidden.append(path)

        hidden = []
        selection = ready.Selection(
            ["produce/x86-64_setup"], [], children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(),
            flags={}, ignore_now=[], hide=hide, unhide=None, pin=None, ignore=lambda patterns: None)
        selection.apply()
        self.assertEqual(selection.refused, ["produce/company"])
        self.assertIn("produce/[Archived]", hidden)
        self.assertIn("Travels", hidden)

    def test_what_the_client_does_not_sync_is_passed_over(self) -> None:
        def hide(path):
            if path == "Travels":  # A Proton Docs document: listed by Proton Drive, never synced
                raise RuntimeError(f"proton_drive hide /my-files/{path}: {ready.NOT_SYNCED}: {path}")
            hidden.append(path)

        hidden = []
        selection = ready.Selection(
            ["produce/x86-64_setup"], [], children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(),
            flags={}, ignore_now=[], hide=hide, ignore=lambda patterns: None)
        selection.apply()
        self.assertEqual(selection.refused, [])
        self.assertIn("consume", hidden)
        self.assertIn("produce/company", hidden)

    def test_any_other_failure_stops(self) -> None:
        def hide(path):
            raise RuntimeError("proton_drive hide: daemon not running")

        selection = ready.Selection(
            ["produce/x86-64_setup"], [], children=lambda folder: DRIVE.get(folder, []), hidden_paths=set(),
            flags={}, ignore_now=[], hide=hide, ignore=lambda patterns: None)
        with self.assertRaises(RuntimeError):
            selection.apply()

    def test_ignored_folders_are_never_touched(self) -> None:
        calls, _ = run(["produce/x86-64_setup"])
        self.assertFalse([p for _, p in calls if "x86-64_setup backups" in p or ".git" in p])

    def test_a_catalogue_keeps_only_the_games_included(self) -> None:
        game = f"{LIBRARY}/19941203 PlayStation/Game A"
        calls, _ = run(["consume/play", game])
        hidden = sorted(p for what, p in calls if what == "hide")
        self.assertEqual(hidden, sorted([f"{LIBRARY}/19890421 Game Boy/Game C.gb",
                                         f"{LIBRARY}/19941203 PlayStation/Game B",
                                         "Travels", "consume/listen", "consume/watch", "exist", "produce"]))
        self.assertNotIn(game, hidden)
        # The platform folders stay listed: Digital Play Interface reads the games from them
        self.assertFalse([p for p in hidden if p.endswith(("PlayStation", "Game Boy"))])

    def test_a_catalogue_is_listed_on_a_machine_that_includes_nothing_around_it(self) -> None:
        # The Deck: RetroArch included, the library listed for Digital Play Interface, no game kept
        calls, _ = run(["produce/x86-64_setup", "consume/play/digital/app/RetroArch"])
        hidden = {p for what, p in calls if what == "hide"}
        for shown in ("consume", "consume/play", "consume/play/digital", LIBRARY, f"{LIBRARY}/19941203 PlayStation",
                      "consume/play/digital/app/RetroArch"):
            self.assertNotIn(shown, hidden)
        self.assertLessEqual({"consume/watch", "consume/listen", "consume/play/digital/games.tsv",
                              f"{LIBRARY}/19941203 PlayStation/Game A", f"{LIBRARY}/19890421 Game Boy/Game C.gb"},
                             hidden)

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

    def test_the_games_kept_under_the_exclusions_carry_over(self) -> None:
        hidden = {f"{LIBRARY}/19941203 PlayStation/Game B", "consume/watch/content"}
        found = ready.kept_games_from_before(LISTED, hidden, lambda folder: DRIVE.get(folder, []))
        self.assertEqual(sorted(found), [f"{LIBRARY}/19890421 Game Boy/Game C.gb",
                                         f"{LIBRARY}/19941203 PlayStation/Game A"])

    def test_the_choices_are_where_choose_files_and_digital_play_interface_write_them(self) -> None:
        spec = importlib.util.spec_from_file_location("dpi_paths", _ROOT / "app/Digital Play Interface/paths.py")
        dpi_paths = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dpi_paths)
        self.assertEqual(ready.CHOSEN, dpi_paths.PROTON_DRIVE_CHOSEN)
        spec = importlib.util.spec_from_file_location(
            "choose_files", _ROOT / "app/Proton Drive/linux/chooser/choose_files.py")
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


class GitCheckoutsAfterApplyTests(unittest.TestCase):
    """What the selection brings here gets its .git back now (config/git_checkouts/)."""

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


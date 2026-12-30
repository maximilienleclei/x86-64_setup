"""The Proton button's list: its rows, the controller, what Done keeps."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play.player_fixes import Fix
from play.player_suggestions import Suggestion
from play.proton import Choice
from ui.input.gamepad import GamepadAction as A
from ui.widget.dialog import ProtonPickerDialog

OLD, NEW = "GE-Proton11-12-x86_64", "GE-Proton11-19-x86_64"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _open(choice):
    dialog = ProtonPickerDialog(Game(id=1, title="G", normalized_title="g"), choice)
    taken = []
    dialog.chosen.connect(lambda *what: taken.append(what))
    dialog.show()
    return dialog, taken


def _marks(dialog):
    return "".join(row.text()[0] for row in dialog.rows[:-1])


def test_the_controller_picks_a_version_and_done_keeps_it(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW))
    assert [r.text() for r in dialog.rows] == ["●  Newest:  GE-Proton 11-19",
                                               "○  Last that worked here:  GE-Proton 11-12", "Done"]
    dialog.handle_nav_action(A.UP)  # Already the first
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.SELECT)
    assert _marks(dialog) == "○●" and dialog.isVisible() and not taken
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.SELECT)
    assert taken == [("GE-Proton11-12", (), False)] and not dialog.isVisible()


def test_newest_follows_later_builds(app):
    dialog, taken = _open(Choice(NEW, OLD, OLD))
    assert _marks(dialog) == "○●"
    dialog.rows[0].click()
    dialog.done_btn.click()
    assert taken == [(None, (), False)]


def test_after_a_failed_start_the_other_one_is_ready_to_pick(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW, failed=True))
    dialog.handle_nav_action(A.SELECT)
    dialog.done_btn.click()
    assert taken == [("GE-Proton11-12", (), False)]


def test_back_or_done_without_a_change_changes_nothing(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW))
    dialog.rows[1].click()
    dialog.handle_nav_action(A.BACK)
    assert not taken and not dialog.isVisible()
    dialog, taken = _open(Choice(NEW, OLD, OLD, options=("-dx11",)))
    dialog.done_btn.click()
    assert not taken and not dialog.isVisible()


def test_options_go_together_and_with_any_version(app):
    older = Suggestion(27, 65, "GE-Proton9-20")
    skip, wayland = Suggestion(74, 209, None, ("--launcher-skip",)), Suggestion(34, 209, None, ("PROTON_ENABLE_WAYLAND=1",))
    dialog, taken = _open(Choice(NEW, None, NEW, suggested=(older, skip, wayland)))
    assert _marks(dialog) == "●○☐☐" and dialog.rows[0].text() == "●  Newest:  GE-Proton 11-19"
    assert "27 of 65 players:  GE-Proton 9-20" in dialog.rows[1].text() and "downloaded" in dialog.rows[1].text()
    assert "Skips the launcher" in dialog.rows[2].text() and "74 of 209 players:  --launcher-skip" in dialog.rows[2].text()
    for row in dialog.rows[1:4]:
        row.click()
    assert _marks(dialog) == "○●☑☑"
    dialog.done_btn.click()
    assert taken == [("GE-Proton9-20", ("--launcher-skip", "PROTON_ENABLE_WAYLAND=1"), False)]
    dialog, taken = _open(Choice(NEW, None, NEW, options=taken[0][1], missing="GE-Proton9-20",
                                  suggested=(older, skip, wayland)))
    assert _marks(dialog) == "○●☑☑"  # On its way
    dialog.rows[2].click()
    dialog.done_btn.click()
    assert taken == [("GE-Proton9-20", ("PROTON_ENABLE_WAYLAND=1",), False)]


def test_an_option_turns_off_those_it_cannot_go_with(app):
    dialog, _ = _open(Choice(NEW, None, NEW, suggested=tuple(
        Suggestion(9, 50, None, (o,)) for o in ("-dx11", "-vulkan", "PROTON_NO_FSYNC=1"))))
    for row in dialog.rows[3], dialog.rows[1], dialog.rows[2]:
        row.click()
    assert _marks(dialog) == "●☐☑☑"


def test_a_choice_no_longer_suggested_stays_shown(app):
    dialog, _ = _open(Choice(NEW, None, OLD, options=("-dx11",)))
    assert _marks(dialog) == "○●☑"
    assert dialog.rows[1].text() == "●  Chosen before:  GE-Proton 11-12" and "chosen before:  -dx11" in dialog.rows[2].text()


def test_a_suggested_version_that_worked_here_is_one_row(app):
    dialog, _ = _open(Choice(NEW, OLD, NEW, suggested=(Suggestion(5, 20, "GE-Proton11-12"),)))
    assert _marks(dialog) == "●○" and "also suggested by 5 of 20" in dialog.rows[1].text()


def test_single_players_fixes_are_folded_until_it_fails(app):
    fixes = (Fix("Had to delete a.dll or it wouldn't launch.", month="2026-01"), Fix("", "-dx11", month="2026-08"),
             Fix("Only works with this one.", None, "GE-Proton10-5", "2026-02", 3))
    dialog, taken = _open(Choice(NEW, None, NEW, fixes=fixes))
    fold, option, build = dialog.rows[1:4]
    assert fold is dialog.fixes_btn and "3 fixes" in fold.text() and option.isHidden() and build.isHidden()
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.DOWN)
    assert dialog.rows[dialog._index] is dialog.done_btn  # Past the folded ones
    dialog.handle_nav_action(A.UP)
    dialog.handle_nav_action(A.SELECT)
    assert option.isVisible() and build.isVisible() and "1 player, 2026-08:  -dx11" in option.text()
    option.click()
    build.click()
    dialog.done_btn.click()
    assert taken == [("GE-Proton10-5", ("-dx11",), False)]
    dialog, _ = _open(Choice(NEW, None, NEW, options=("-dx11",), missing="GE-Proton10-5", fixes=fixes))
    assert [r.text()[0] for r in dialog.rows] == ["○", "▾", "☑", "●", "D"] and dialog.rows[2].isVisible()  # Each once
    dialog, _ = _open(Choice(NEW, None, NEW, failed=True, fixes=fixes))
    assert dialog.rows[2].isVisible() and dialog.rows[dialog._index] is dialog.fixes_btn


def test_why_it_failed_and_what_is_worth_a_try(app):
    from PyQt6.QtWidgets import QLabel
    dialog, taken = _open(Choice(NEW, None, NEW, failed=True, why="The graphics didn't start.", guesses=("PROTON_USE_WINED3D=1",)))
    assert any("The graphics didn't start." in label.text() for label in dialog.findChildren(QLabel))
    dialog.handle_nav_action(A.SELECT)  # Ready to try
    dialog.done_btn.click()
    assert taken == [(None, ("PROTON_USE_WINED3D=1",), False)]


def test_saving_graphics_memory_is_said_and_can_be_undone(app):
    dialog, taken = _open(Choice(NEW, None, NEW, saving=2, saving_why="Proton said the graphics card ran out of memory.",
                                 card=12227))
    assert dialog.saving_row.text() == ("☑  Step 2 of 3: told the graphics card has 85% of its memory\n"
                                        "      VKD3D_CONFIG=no_upload_hvv, DXVK_CONFIG=dxgi.maxDeviceMemory=10392")
    dialog.done_btn.click()
    assert taken == []  # Nothing changed
    dialog, taken = _open(Choice(NEW, None, NEW, saving=1))
    dialog.saving_row.click()
    assert dialog.saving_row.text().startswith("☐  Step 1 of 3")
    dialog.done_btn.click()
    assert taken == [(None, (), False)]
    dialog, _ = _open(Choice(NEW, None, NEW))
    assert dialog.saving_row is None

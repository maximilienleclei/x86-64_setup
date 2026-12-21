"""The Proton button's list: its rows, the controller, what Done keeps."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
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
    assert taken == [("GE-Proton11-12", ())] and not dialog.isVisible()


def test_newest_follows_later_builds(app):
    dialog, taken = _open(Choice(NEW, OLD, OLD))
    assert _marks(dialog) == "○●"
    dialog.rows[0].click()
    dialog.done_btn.click()
    assert taken == [(None, ())]


def test_after_a_failed_start_the_other_one_is_ready_to_pick(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW, failed=True))
    dialog.handle_nav_action(A.SELECT)
    dialog.done_btn.click()
    assert taken == [("GE-Proton11-12", ())]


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
    assert taken == [("GE-Proton9-20", ("--launcher-skip", "PROTON_ENABLE_WAYLAND=1"))]
    dialog, taken = _open(Choice(NEW, None, NEW, options=taken[0][1], missing="GE-Proton9-20",
                                  suggested=(older, skip, wayland)))
    assert _marks(dialog) == "○●☑☑"  # On its way
    dialog.rows[2].click()
    dialog.done_btn.click()
    assert taken == [("GE-Proton9-20", ("PROTON_ENABLE_WAYLAND=1",))]


def test_an_option_turns_off_those_it_cannot_go_with(app):
    dialog, _ = _open(Choice(NEW, None, NEW, suggested=tuple(
        Suggestion(9, 50, None, (o,)) for o in ("-dx11", "-vulkan", "PROTON_NO_ESYNC=1"))))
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

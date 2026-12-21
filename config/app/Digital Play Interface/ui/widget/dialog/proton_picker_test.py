"""The Proton button's list: its rows, the controller, what a press chooses."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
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
    dialog.chosen.connect(taken.append)
    dialog.show()
    return dialog, taken


def test_rows_mark_the_one_in_use_and_the_controller_takes_one(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW))
    assert [r.text() for r in dialog.rows] == ["●  Newest:  GE-Proton 11-19",
                                               "○  Last that worked here:  GE-Proton 11-12"]
    dialog.handle_nav_action(A.UP)  # Already the first
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.DOWN)
    dialog.handle_nav_action(A.SELECT)
    assert taken == [OLD] and not dialog.isVisible()


def test_newest_follows_later_builds(app):
    dialog, taken = _open(Choice(NEW, OLD, OLD))
    assert dialog.rows[1].text().startswith("●")
    dialog.rows[0].click()
    assert taken == [None]


def test_after_a_failed_start_the_other_one_is_ready_to_take(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW, failed=True))
    dialog.handle_nav_action(A.SELECT)
    assert taken == [OLD]


def test_back_changes_nothing(app):
    dialog, taken = _open(Choice(NEW, OLD, NEW))
    dialog.handle_nav_action(A.BACK)
    assert not taken and not dialog.isVisible()

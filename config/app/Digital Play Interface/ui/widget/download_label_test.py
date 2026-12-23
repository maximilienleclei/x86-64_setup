"""Download's button: a source pressed once that would fill a hard drive asks first (Confirm)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QPushButton

from ui.widget.download_label import DownloadLabel


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_confirm_is_one_button_that_starts_the_source_pressed(app):
    label = DownloadLabel(QPushButton())
    chosen = []
    label.chosen.connect(chosen.append)
    label.set_sources([QIcon(), "#123456", "#654321"], 33 * 10**9, False)
    assert label.count() == 3 and label.move(1) and not label.confirming()
    label.set_sources([QIcon(), "#123456", "#654321"], 33 * 10**9, False, confirm=(2, 120 * 10**9))
    assert label.count() == 1 and label.confirming() and not label.move(1)
    assert label.text().strip() == "120.0 GB"  # What it would leave, instead of the size
    label.activate()
    assert chosen == [2]
    label.set_sources([QIcon()], 33 * 10**9, False, job=0.5, confirm=(0, 10**9))  # A job: Cancel, never Confirm
    assert not label.confirming()

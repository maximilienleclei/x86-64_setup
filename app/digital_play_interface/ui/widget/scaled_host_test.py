"""The interface scales with the window (ScaledHost)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMainWindow, QVBoxLayout, QWidget

from ui.widget.scaled_host import REFERENCE, ScaledHost, host_window, scale_dialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("size,scale,logical", [
    (QSize(1280, 720), 1.0, QSize(1280, 720)),
    (QSize(640, 360), 0.5, QSize(1280, 720)),
    (QSize(1920, 1080), 1.5, QSize(1280, 720)),
    (QSize(1920, 540), 0.75, QSize(2560, 720)),   # Wide: more room across
    (QSize(640, 720), 0.5, QSize(1280, 1440)),    # Tall: more room down
])
def test_scale_keeps_the_reference_size_in_view(app, size, scale, logical):
    window = QMainWindow()
    content = QWidget()
    host = ScaledHost(content)
    window.setCentralWidget(host)
    window.resize(size)
    window.show()
    app.processEvents()
    assert host.scale_factor == pytest.approx(scale)
    assert content.size() == logical
    assert content.width() >= REFERENCE.width() and content.height() >= REFERENCE.height()
    assert host_window(QLabel(parent=content)) is window  # Through the scene
    window.close()


def test_scaled_dialog_keeps_its_contents_and_style(app):
    dialog = QDialog()
    dialog.setStyleSheet("QDialog { background-color: #123456; }")
    layout = QVBoxLayout(dialog)
    field = QLineEdit("text")
    layout.addWidget(field)
    dialog.resize(400, 300)
    host = scale_dialog(dialog, 0.5)
    assert dialog.size() == QSize(200, 150)
    assert field.window() is host.content and "#dialogContent" in host.content.styleSheet()

"""The interface scales with the window (ScaledHost)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, QSize
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QMainWindow, QVBoxLayout, QWidget

from ui.widget.scaled_host import REFERENCE, ScaledHost, host_window, scale_dialog, to_global


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("size,scales", [
    (QSize(1280, 720), (1.0, 1.0)),
    (QSize(640, 360), (0.5, 0.5)),
    (QSize(1920, 1080), (1.5, 1.5)),
    (QSize(1920, 540), (1.5, 0.75)),   # Wide: stretched across
    (QSize(640, 720), (0.5, 1.0)),     # Tall: stretched down
])
def test_content_is_stretched_to_the_window(app, size, scales):
    window = QMainWindow()
    content = QWidget()
    host = ScaledHost(content)
    window.setCentralWidget(host)
    window.resize(size)
    window.show()
    app.processEvents()
    assert host.scales == pytest.approx(scales)
    assert content.size() == REFERENCE  # Always the same layout
    assert host_window(QLabel(parent=content)) is window  # Through the scene
    window.close()


def test_scaled_dialog_keeps_its_contents_and_style(app):
    dialog = QDialog()
    dialog.setStyleSheet("QDialog { background-color: #123456; }")
    layout = QVBoxLayout(dialog)
    field = QLineEdit("text")
    layout.addWidget(field)
    dialog.resize(400, 300)
    host = scale_dialog(dialog, (0.5, 1.0))
    assert dialog.size() == QSize(200, 300)
    assert field.window() is host.content and "#dialogContent" in host.content.styleSheet()


def test_a_point_inside_is_found_on_the_screen_scaled(app):
    window = QMainWindow()
    content = QWidget()
    label = QLabel(parent=content)
    label.move(100, 40)
    host = ScaledHost(content)
    window.setCentralWidget(host)
    window.resize(1920, 1080)
    window.show()
    app.processEvents()
    origin = host.viewport().mapToGlobal(QPoint(0, 0))
    assert to_global(label, QPoint(10, 0)) - origin == QPoint(165, 60)
    window.close()

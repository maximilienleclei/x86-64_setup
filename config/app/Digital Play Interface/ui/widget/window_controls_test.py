"""The window buttons' colours when hovered, d-padded onto or pressed: minimize amber, fullscreen green (entering
it) or yellow (leaving it, its icon dark), close red."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_each_window_button_lights_in_its_colour(app):
    from ui.widget.detail import GameDetail
    from ui.widget.window_controls import WindowControls
    detail = GameDetail()
    controls = WindowControls(detail)  # (Gone with it)
    for btn in controls.buttons():
        detail.add_nav_button(btn, *controls.styles_for(btn))
    controls.styles_changed.connect(lambda btn: detail.set_nav_button_styles(btn, *controls.styles_for(btn)))
    minimize, fullscreen, close = controls.buttons()
    assert "#dca11b" in controls.styles_for(minimize)[1]
    assert "#c42b1c" in controls.styles_for(close)[1]
    assert "#2e9e44" in controls.styles_for(fullscreen)[1]  # Pressing it enters fullscreen: green
    controls.update_state(fullscreen=True)
    assert "#d8c81c" in controls.styles_for(fullscreen)[1]  # Leaves it: yellow
    assert detail._extra_button_styles[fullscreen] == controls.styles_for(fullscreen)
    controls.update_state(fullscreen=False)
    assert "#2e9e44" in detail._extra_button_styles[fullscreen][1]
    controls.update_state(fullscreen=True)
    normal, focused = controls.styles_for(fullscreen)
    assert "QPushButton:pressed { background-color: #d8c81c; }" in normal  # Pressed: no darker shade
    from ui.theme import set_style
    set_style(fullscreen, focused)  # D-padded onto: its icon dark
    QApplication.processEvents()
    assert fullscreen.icon().cacheKey() == controls._icon_exit_lit.cacheKey()
    set_style(fullscreen, normal)
    QApplication.processEvents()
    assert fullscreen.icon().cacheKey() == controls._icon_exit.cacheKey()
    detail.deleteLater()
    QApplication.processEvents()

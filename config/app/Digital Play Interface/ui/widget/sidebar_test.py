"""Sidebar: a game's squares (where it is, on any machine)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_games_squares_are_this_machines_storages_and_the_other_machines_places(app, monkeypatch):
    from play import storage
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    from ui.widget import sidebar as sidebar_module
    monkeypatch.setattr(sidebar_module, "this_host", lambda: "legion")
    sidebar = sidebar_module.Sidebar()
    try:
        _check(sidebar)
    finally:
        sidebar.deleteLater()  # Gone now, not whenever the garbage collector gets to it (in another test)
        app.processEvents()


def _check(sidebar):
    sidebar.set_installed_games({"celeste": ["proton", "ehdd"]})  # The library here is this machine's Home
    sidebar.set_remote_places({"celeste": {"home:desktop"}, "elden ring": {"nvme"}})
    assert sidebar._places("celeste") == {"home:legion", "ehdd", "home:desktop"}
    assert sidebar._places("elden ring") == {"nvme"}
    assert sidebar._places("hades") is None

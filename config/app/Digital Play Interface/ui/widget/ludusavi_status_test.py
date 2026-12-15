from pathlib import Path

from PyQt6.QtWidgets import QApplication

from save.retroarch import SaveFile
from .ludusavi_status import CYAN, GREEN, PINK, BackupSection, LudusaviStatus


def _row(panel, row):
    return tuple(panel.item(row, column).text() for column in range(3))


def _color(panel, row):
    return panel.item(row, 1).foreground().color().name().upper()


def test_retroarch_files_and_switching_to_windows():
    _app = QApplication.instance() or QApplication([])  # Kept alive while the test runs
    panel = BackupSection()
    panel.set_retroarch_loading()
    panel.set_retroarch_files([SaveFile(Path('/example/Zelda.state1'), 1700000000, 'State 1', 'legion'),
                               SaveFile(Path('/example/Zelda.srm'), 1600000000, 'Save'),
                               SaveFile(Path('/example/Zelda.srm'), 1500000000, 'Save', 's10')])  # An older change
    assert _row(panel, 0)[1:] == ('State 1', 'legion')
    assert panel.item(0, 1).toolTip() == '/example/Zelda.state1'
    assert _row(panel, 1)[1:] == ('Save', '?')  # Not recorded
    assert _row(panel, 2)[1:] == ('Save', 's10')
    assert _color(panel, 0) == GREEN.upper()
    panel.set_transfers(frozenset({'/example/Zelda.state1'}), frozenset({'/example/Zelda.srm'}))
    assert _color(panel, 0) == PINK.upper()  # Being sent
    assert _color(panel, 1) == CYAN.upper()  # Being brought
    assert _color(panel, 2) == GREEN.upper()  # A change before: nothing moves it
    panel.set_history([])
    panel.set_live(None)
    assert panel.item(0, 1) is None or not panel.item(0, 1).text()
    panel.set_retroarch_files([])
    assert panel.rowCount() == 1
    assert panel.item(0, 1) is None or not panel.item(0, 1).text()
    panel.set_retroarch_files(None)
    assert panel.item(0, 1).text() == 'Unavailable'


def test_windows_now_then_events():
    _app = QApplication.instance() or QApplication([])
    panel = BackupSection()
    panel.set_history([("2026-12-06T20:44:00", "Synced", "legion"), ("2026-12-06T19:00:00", "Restored", "desktop")])
    assert [_row(panel, row)[1:] for row in range(2)] == [("Synced", ""), ("Restored", "desktop")]
    panel.set_live(LudusaviStatus.UPLOADING, "legion")
    assert _row(panel, 0) == ("Now", "Uploading...", "")  # Only ever this machine's: not named
    panel.set_live(LudusaviStatus.DOWNLOADING, "desktop")
    assert _row(panel, 0) == ("Now", "Downloading...", "desktop")
    panel.set_live(LudusaviStatus.UPLOADING, "legion")
    assert _color(panel, 0) == PINK.upper()
    panel.set_live(None)  # Done: only the events
    assert _row(panel, 0)[1] == "Synced"


def test_a_failure_says_whose_saves():
    """This machine's name: its backup failed; another's: restoring its saves did."""
    app = QApplication.instance() or QApplication([])
    panel = BackupSection()
    panel.set_history([("2026-12-06T19:00:00", "Failed", "legion"), ("2026-12-06T20:44:00", "Failed", "desktop")])
    assert [_row(panel, row)[1:] for row in range(2)] == [("Failed", "desktop"), ("Failed", "legion")]
    app.processEvents()

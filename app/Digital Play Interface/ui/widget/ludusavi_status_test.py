from pathlib import Path

from PyQt6.QtWidgets import QApplication

from save.retroarch import SaveFile
from .ludusavi_status import BackupSection, LudusaviStatus


def test_retroarch_files_and_switching_to_windows():
    _app = QApplication.instance() or QApplication([])  # Kept alive while the test runs
    panel = BackupSection()
    panel.set_retroarch_loading()
    panel.set_retroarch_files([SaveFile(Path('/example/Zelda.state1'), 1700000000, 'State 1', 'legion'),
                               SaveFile(Path('/example/Zelda.srm'), 1600000000, 'Save')])
    assert panel.item(0, 1).text() == '● State 1' and panel.item(0, 2).text() == 'legion'
    assert panel.item(0, 1).toolTip() == '/example/Zelda.state1'
    assert panel.item(1, 1).text() == '● Save' and panel.item(1, 2).text() == ''  # Not recorded
    assert panel._history == []
    panel.set_history([])
    panel.set_status(LudusaviStatus.NO_BACKUP)
    assert panel.item(0, 1) is None or not panel.item(0, 1).text()
    panel.set_retroarch_files([])
    assert panel.rowCount() == 1
    assert panel.item(0, 1) is None or not panel.item(0, 1).text()
    panel.set_retroarch_files(None)
    assert panel.item(0, 1).text() == 'Unavailable'


def test_windows_history_shows_whose_saves():
    _app = QApplication.instance() or QApplication([])
    panel = BackupSection()
    panel.set_history([("2026-12-06T20:44:00", "Synced", "legion"), ("2026-12-06T19:00:00", "Synced", "")][::-1])
    assert [panel.item(row, 2).text() for row in range(2)] == ["legion", ""]
    panel.set_status(LudusaviStatus.BACKUP_NEWER, "desktop")
    assert (panel.item(0, 0).text(), panel.item(0, 1).text(), panel.item(0, 2).text()) == (
        panel.item(0, 0).text(), "● Backup newer", "desktop")

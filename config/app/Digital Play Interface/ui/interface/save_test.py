"""SavesService: backups / restores run in the background and are tracked per game."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from save.backup import BackupStore, SyncState
from save.ludusavi import OperationResult
from ui.interface import save as save_mod


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def service(app, tmp_path, monkeypatch):
    monkeypatch.setattr(save_mod, "BACKUP_PATH", tmp_path)
    monkeypatch.setattr(save_mod, "ensure_config", lambda *a, **k: False)
    monkeypatch.setattr(save_mod, "machine_name", lambda: "desktop")
    monkeypatch.setattr(save_mod, "find_name", lambda title, steam_id=None, name=None: title.title())
    return save_mod.SavesService()


def _run(service, start, signal):
    """Start a job and wait for its result."""
    results = []
    signal.connect(lambda title, result: results.append(result))
    start()
    end = time.monotonic() + 5
    while not results and time.monotonic() < end:
        QApplication.instance().processEvents()
        time.sleep(0.005)
    service.cancel_all()
    return results[0]


def _fake_backup(tmp_path, monkeypatch, processed=1):
    def backup(title, backup_base_path=None, ludusavi_name=None):
        if processed:
            (tmp_path / title).mkdir(exist_ok=True)
            (tmp_path / title / "mapping.yaml").write_text("saves")
        return OperationResult(success=True, games_processed=processed)
    monkeypatch.setattr(save_mod, "backup_game", backup)


def test_a_backup_becomes_the_backup_and_clears_the_flag(service, tmp_path, monkeypatch):
    _fake_backup(tmp_path, monkeypatch)
    service.mark_needs_backup("Game")
    assert service.get_sync_state("Game") == SyncState.LOCAL_NEWER
    result = _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert result.success
    assert service.backup_of("Game").machine == "desktop"
    assert service.get_sync_state("Game") == SyncState.SYNCED


def test_backup_without_saves_makes_no_backup(service, tmp_path, monkeypatch):
    _fake_backup(tmp_path, monkeypatch)
    _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    first = service.backup_of("Game")
    _fake_backup(tmp_path, monkeypatch, processed=0)
    service.mark_needs_backup("Game")
    result = _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert result.success
    assert service.backup_of("Game") == first  # Still the first
    assert service.get_sync_state("Game") == SyncState.SYNCED


def test_busy_while_a_job_runs(service, tmp_path, monkeypatch):
    seen = []

    def backup(title, backup_base_path=None, ludusavi_name=None):
        seen.append(service.busy_job(title))
        return OperationResult(success=True)
    monkeypatch.setattr(save_mod, "backup_game", backup)
    _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert seen == ["backup"]
    assert service.busy_job("Game") is None


def test_another_machines_backup_is_restored_here(service, tmp_path, monkeypatch):
    other = BackupStore(tmp_path, "legion")
    (tmp_path / "Game").mkdir()
    other.backed_up("Game")
    assert service.get_sync_state("Game") == SyncState.BACKUP_NEWER
    monkeypatch.setattr(save_mod, "restore_game", lambda title, ludusavi_name=None: OperationResult(success=True))
    result = _run(service, lambda: service.restore_async("Game", service.backup_of("Game")), service.restore_finished)
    assert result.success
    assert service.get_sync_state("Game") == SyncState.SYNCED


def test_a_failed_restore_leaves_the_backup_newer(service, tmp_path, monkeypatch):
    (tmp_path / "Game").mkdir()
    BackupStore(tmp_path, "legion").backed_up("Game")
    monkeypatch.setattr(save_mod, "restore_game", lambda title, ludusavi_name=None:
                        OperationResult(success=False, error_message="no"))
    result = _run(service, lambda: service.restore_async("Game", service.backup_of("Game")), service.restore_finished)
    assert not result.success
    assert service.get_sync_state("Game") == SyncState.BACKUP_NEWER


def test_record_event_once_per_backup(service, tmp_path):
    backup = BackupStore(tmp_path, "legion").backed_up("Game")
    assert service.record_event("Game", "Restored", backup=backup)
    assert not service.record_event("Game", "Restored", backup=service.backup_of("Game"))
    service.record_event("Game", "Failed", "desktop")
    assert [(text, machine) for _, text, machine in service.load_status_history("Game")] == [
        ("Restored", "legion"), ("Failed", "desktop")]


def test_ludusavi_gets_its_own_name_for_the_game(service, tmp_path, monkeypatch):
    """Ludusavi matches names exactly: it's given find_name()'s, from the Steam ID and games.tsv name."""
    asked = []
    monkeypatch.setattr(save_mod, "find_name", lambda title, steam_id=None, name=None:
                        asked.append((title, steam_id, name)) or "12 Orbits")
    given = []
    monkeypatch.setattr(save_mod, "backup_game", lambda title, backup_base_path=None, ludusavi_name=None:
                        given.append(ludusavi_name) or OperationResult(success=True, games_processed=0))
    _run(service, lambda: service.backup_game_async("12 orbits", 529950, "12 orbits"), service.backup_finished)
    assert asked == [("12 orbits", 529950, "12 orbits")] and given == ["12 Orbits"]


def test_a_backup_not_all_here_yet_is_not_restored(service, tmp_path, monkeypatch):
    other = BackupStore(tmp_path, "legion")
    (tmp_path / "Game").mkdir()
    (tmp_path / "Game" / "mapping.yaml").write_text("files")
    other.backed_up("Game")
    (tmp_path / "Game" / "mapping.yaml").unlink()
    restored = []
    monkeypatch.setattr(save_mod, "restore_game", lambda title, ludusavi_name=None: restored.append(title))
    result = _run(service, lambda: service.restore_async("Game", service.backup_of("Game")), service.restore_finished)
    assert not result.success and result.error_message == save_mod.NOT_ALL_HERE
    assert restored == [] and service.get_sync_state("Game") == SyncState.BACKUP_NEWER


def test_a_backup_of_this_machine_is_uploading_until_recorded(service, tmp_path, monkeypatch):
    monkeypatch.setattr(save_mod, "machine_name", lambda: "desktop")
    (tmp_path / "Game").mkdir(exist_ok=True)
    (tmp_path / "Game" / "mapping.yaml").write_text("saves")
    backup = BackupStore(tmp_path, "desktop").backed_up("Game")
    assert service.uploading("Game", backup)
    assert [p.name for p in service._store.backup_files("Game")] == ["mapping.yaml", "backup.json"]
    service.record_event("Game", "Synced", backup=backup)
    assert not service.uploading("Game", backup)
    other = BackupStore(tmp_path, "legion").backed_up("Game")
    assert not service.uploading("Game", other)  # Another machine's: it sends it

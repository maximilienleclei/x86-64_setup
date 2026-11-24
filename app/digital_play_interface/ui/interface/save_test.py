"""SavesService: backups / restores run in the background and are tracked per game."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from save.ludusavi import OperationResult
from ui.interface import save as save_mod


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def service(app, tmp_path, monkeypatch):
    monkeypatch.setattr(save_mod, "BACKUP_PATH", tmp_path)
    monkeypatch.setattr(save_mod, "ensure_config", lambda *a, **k: False)
    monkeypatch.setattr(save_mod, "get_machine_name", lambda: "desktop")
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


def test_backup_makes_a_session_and_clears_the_flag(service, tmp_path, monkeypatch):
    _fake_backup(tmp_path, monkeypatch)
    service.mark_needs_backup("Game")
    result = _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert result.success
    assert len(list((tmp_path / "Game" / "session").iterdir())) == 1
    assert not service._storage.needs_backup("Game")


def test_backup_without_saves_makes_no_session(service, tmp_path, monkeypatch):
    _fake_backup(tmp_path, monkeypatch)
    _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    _fake_backup(tmp_path, monkeypatch, processed=0)
    service.mark_needs_backup("Game")
    result = _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert result.success
    assert len(list((tmp_path / "Game" / "session").iterdir())) == 1  # Still only the first
    assert not service._storage.needs_backup("Game")


def test_busy_while_a_job_runs(service, tmp_path, monkeypatch):
    seen = []

    def backup(title, backup_base_path=None, ludusavi_name=None):
        seen.append(service.busy_job(title))
        return OperationResult(success=True)
    monkeypatch.setattr(save_mod, "backup_game", backup)
    _run(service, lambda: service.backup_game_async("Game"), service.backup_finished)
    assert seen == ["backup"]
    assert service.busy_job("Game") is None


def test_restore_of_a_session_that_is_not_there_fails(service, tmp_path, monkeypatch):
    """E.g. Proton Drive hasn't brought its files yet: nothing is restored, and the
    session doesn't become the current one."""
    restored = []
    monkeypatch.setattr(save_mod, "restore_game", lambda title: restored.append(title))
    (tmp_path / "Game").mkdir()
    result = _run(service, lambda: service.restore_and_update_session("Game", "missing"), service.restore_finished)
    assert not result.success
    assert restored == []
    assert service._storage.load_current_session_info("Game") is None


def test_record_status_skips_repeats(service):
    service.record_status("Game", "Synced")
    service.record_status("Game", "Synced")
    service.record_status("Game", "Failed")
    assert [text for _, text in service.load_status_history("Game")] == ["Synced", "Failed"]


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

"""The newest backup wins, and folders from the session tree are converted."""

import json

from save.backup import BackupStore, SyncState


def _store(tmp_path, machine):
    (tmp_path / "Game").mkdir(exist_ok=True)
    return BackupStore(tmp_path, machine)


def test_nothing_backed_up_nor_played(tmp_path):
    assert _store(tmp_path, "desktop").state("Game") == SyncState.NO_BACKUP


def test_the_newest_backup_wins(tmp_path):
    desktop, legion = _store(tmp_path, "desktop"), _store(tmp_path, "legion")
    desktop.backed_up("Game")
    assert desktop.state("Game") == SyncState.SYNCED
    assert legion.state("Game") == SyncState.BACKUP_NEWER
    legion.restored("Game", legion.backup("Game"))
    assert legion.state("Game") == SyncState.SYNCED
    legion.backed_up("Game")  # Played on legion
    assert desktop.state("Game") == SyncState.BACKUP_NEWER
    assert desktop.backup("Game").machine == "legion"


def test_saves_played_here_win_until_backed_up(tmp_path):
    desktop, legion = _store(tmp_path, "desktop"), _store(tmp_path, "legion")
    legion.backed_up("Game")
    desktop.set_needs_backup("Game")  # Played here meanwhile: never restored over
    assert desktop.state("Game") == SyncState.LOCAL_NEWER
    desktop.backed_up("Game")
    desktop.clear_needs_backup("Game")
    assert desktop.state("Game") == SyncState.SYNCED
    assert legion.state("Game") == SyncState.BACKUP_NEWER


def _old_session(folder, host, session_id, timestamp, parent=None, saves="saves"):
    """A machine's session as the session tree kept it."""
    (folder / "session" / session_id).mkdir(parents=True)
    (folder / "session" / session_id / "mapping.yaml").write_text(saves)
    history_file = folder / f"history_{host}.json"
    history = json.loads(history_file.read_text()) if history_file.exists() else {"game_title": "Game", "sessions": {}}
    history["sessions"][session_id] = {"session_id": session_id, "parent_session_id": parent, "machine_id": host,
                                       "machine_name": host, "timestamp": timestamp, "is_synced": False}
    history_file.write_text(json.dumps(history))
    (folder / f"current_{host}.json").write_text(json.dumps({"current_session_id": session_id}))


def test_a_session_tree_reads_as_its_newest_session(tmp_path):
    desktop = _store(tmp_path, "desktop")
    folder = tmp_path / "Game"
    _old_session(folder, "desktop", "a", "2026-12-01T10:00:00")
    _old_session(folder, "legion", "b", "2026-12-02T10:00:00", parent="a")
    assert desktop.backup("Game").id == "b" and desktop.backup("Game").machine == "legion"
    assert desktop.state("Game") == SyncState.BACKUP_NEWER
    assert _store(tmp_path, "legion").state("Game") == SyncState.SYNCED


def test_a_newest_session_not_synced_here_yet_is_no_backup_yet(tmp_path):
    folder = tmp_path / "Game"
    _store(tmp_path, "desktop")
    _old_session(folder, "legion", "b", "2026-12-02T10:00:00")
    (folder / "session" / "b" / "mapping.yaml").unlink()
    (folder / "session" / "b").rmdir()
    assert BackupStore(tmp_path, "desktop").backup("Game") is None


def test_converting_keeps_the_newest_session_and_who_has_it(tmp_path):
    desktop = _store(tmp_path, "desktop")
    folder = tmp_path / "Game"
    _old_session(folder, "desktop", "a", "2026-12-01T10:00:00", saves="old")
    _old_session(folder, "legion", "b", "2026-12-02T10:00:00", parent="a", saves="new")
    (folder / "discarded").mkdir()
    (folder / "status_history_desktop.json").write_text("[]")
    desktop.convert("Game")
    assert (folder / "mapping.yaml").read_text() == "new"  # Where Ludusavi restores from
    assert sorted(p.name for p in folder.iterdir()) == [
        "backup.json", "machine_desktop.json", "machine_legion.json", "mapping.yaml", "status_history_desktop.json"]
    assert desktop.backup("Game").id == "b" and not desktop.backup("Game").old_session
    assert desktop.state("Game") == SyncState.BACKUP_NEWER
    assert _store(tmp_path, "legion").state("Game") == SyncState.SYNCED
    desktop.convert("Game")  # Again: nothing to do
    assert (folder / "mapping.yaml").read_text() == "new"


def test_status_history_is_kept_per_machine(tmp_path):
    desktop = _store(tmp_path, "desktop")
    desktop.record_event("Game", "Synced", "desktop")
    assert [e["status"] for e in desktop.load_status_history("Game")] == ["Synced"]
    assert _store(tmp_path, "legion").load_status_history("Game") == []


def test_the_table_shows_every_machines_synced(tmp_path):
    desktop, legion = _store(tmp_path, "desktop"), _store(tmp_path, "legion")
    desktop.record_event("Game", "Synced", "desktop", timestamp="2026-12-01T10:00:00")
    legion.record_event("Game", "Restored", "desktop", timestamp="2026-12-01T11:00:00")
    legion.record_event("Game", "Synced", "legion", timestamp="2026-12-01T12:00:00")
    legion.record_event("Game", "Failed", "legion", timestamp="2026-12-01T13:00:00")
    assert [(e["status"], e["machine"]) for e in desktop.table_history("Game")] == [
        ("Synced", "desktop"), ("Synced", "legion")]  # legion's Restored and Failed were about legion
    assert [e["status"] for e in desktop.load_status_history("Game")] == ["Synced"]  # Its own file unchanged


def test_history_keeps_events_one_synced_per_session(tmp_path):
    desktop = _store(tmp_path, "desktop")
    (tmp_path / "Game" / "status_history_desktop.json").write_text(json.dumps(
        [{"timestamp": "2026-12-01T10:00:00", "status": "Backing up..."},  # A step, from before: left out
         {"timestamp": "2026-12-01T10:01:00", "status": "Synced"}]))
    desktop.set_needs_backup("Game", "session-1")
    first = desktop.backed_up("Game")
    assert first.session == "session-1"
    assert desktop.record_event("Game", "Synced", "desktop", first.id, first.session, "2026-12-02T10:00:00")
    assert not desktop.record_event("Game", "Synced", "desktop", first.id, first.session)  # Once
    second = desktop.backed_up("Game")  # Later in the same session: replaces it
    desktop.record_event("Game", "Synced", "desktop", second.id, second.session, "2026-12-02T10:05:00")
    history = desktop.load_status_history("Game")
    assert [(e["status"], e["timestamp"]) for e in history] == [
        ("Synced", "2026-12-01T10:01:00"), ("Synced", "2026-12-02T10:05:00")]
    assert desktop.recorded("Game", second.id, "Synced") and not desktop.recorded("Game", first.id, "Synced")
    for i in range(20):
        desktop.record_event("Game", "Failed", "desktop", timestamp=f"2026-12-03T10:{i:02}:00")
    assert len(desktop.load_status_history("Game")) == 15


def test_a_backup_is_restored_only_once_all_its_files_are_here(tmp_path):
    desktop = _store(tmp_path, "desktop")
    folder = tmp_path / "Game"
    (folder / "drive-0").mkdir()
    (folder / "drive-0" / "save.dat").write_text("progress")
    (folder / "mapping.yaml").write_text("files")
    backup = desktop.backed_up("Game")
    assert backup.files == 2 and desktop.all_here("Game", desktop.backup("Game"))
    (folder / "drive-0" / "save.dat").unlink()  # Proton Drive hasn't brought it yet
    assert not desktop.all_here("Game", desktop.backup("Game"))

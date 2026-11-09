from save.dropbox import SyncStatus, _parse_status


def test_parse_status():
    assert _parse_status("Up to date") == SyncStatus.OK
    assert _parse_status("Syncing paused") == SyncStatus.PAUSED  # Was SYNC (pulsing blue)
    assert _parse_status("Paused") == SyncStatus.PAUSED
    assert _parse_status("Syncing 3 files • 2 sec") == SyncStatus.SYNC
    assert _parse_status("Indexing...") == SyncStatus.SYNC
    assert _parse_status("Dropbox isn't running!") == SyncStatus.OFFLINE
    assert _parse_status("") == SyncStatus.UNKNOWN

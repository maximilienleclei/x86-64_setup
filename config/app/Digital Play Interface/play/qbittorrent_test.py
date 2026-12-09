import json
from pathlib import Path

from play import qbittorrent


def test_record_move_writes_one_note_per_move(tmp_path):
    moves = tmp_path / "moves"
    first = qbittorrent.record_move(Path("/a/Game"), Path("/b/Game"), moves)
    second = qbittorrent.record_move(Path("/b/Game"), Path("/c/Game"), moves)
    assert first != second and sorted(moves.glob("*.json")) == [first, second]  # Oldest first by name
    assert json.loads(first.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}
    assert not list(moves.glob(".*"))  # No half-written note left


def test_record_move_never_fails_the_move(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("")
    assert qbittorrent.record_move(Path("/a"), Path("/b"), blocked / "moves") is None


def test_record_delete_points_at_the_copy_left(tmp_path):
    moves = tmp_path / "moves"
    note = qbittorrent.record_delete(Path("/a/Game"), [Path("/b/Game")], moves)
    assert json.loads(note.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}
    assert qbittorrent.record_delete(Path("/b/Game"), [], moves) is None  # The last copy: nothing to follow
    # Several left: to the first (only a torrent that had the deleted copy follows it)
    note = qbittorrent.record_delete(Path("/a/Game"), [Path("/b/Game"), Path("/c/Game")], moves)
    assert json.loads(note.read_text()) == {"src": "/a/Game", "dest": "/b/Game"}

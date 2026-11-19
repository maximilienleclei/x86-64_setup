"""Log files."""

import logging
from datetime import date

import log_files


def test_todays_file_written_and_old_ones_pruned(tmp_path):
    old, kept = tmp_path / "interface-2025-12-31.log", tmp_path / "interface-2026-01-01.log"  # 14 days: Jan 1-14
    old.write_text("old"); kept.write_text("kept")
    path = log_files.setup(tmp_path, today=date(2026, 1, 14))
    try:
        logging.getLogger("x").info("hello")
        assert path == tmp_path / "interface-2026-01-14.log"
        assert "x: hello" in path.read_text()
        assert not old.exists() and kept.exists()
    finally:
        logging.basicConfig(force=True, handlers=[logging.NullHandler()])


def test_unwritable_folder_still_logs_to_stderr(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert log_files.setup(blocker / "logs") is None
    logging.basicConfig(force=True, handlers=[logging.NullHandler()])


def test_game_log_names(tmp_path):
    assert log_files.game_log("ac/dc: live", tmp_path) == tmp_path / "games/ac_dc: live.log"

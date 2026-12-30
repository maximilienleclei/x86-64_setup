"""Ludusavi wrapper: failures to even run ludusavi are reported, not raised."""

import json
import subprocess

from save import ludusavi


def test_available_when_on_the_path(monkeypatch):
    monkeypatch.setattr(ludusavi.shutil, "which", lambda name: "/usr/bin/ludusavi")
    assert ludusavi.is_available()
    monkeypatch.setattr(ludusavi.shutil, "which", lambda name: None)
    assert not ludusavi.is_available()


def test_missing_ludusavi_is_a_failed_backup(monkeypatch):
    def run(*args, **kwargs):
        raise FileNotFoundError("ludusavi")
    monkeypatch.setattr(ludusavi.subprocess, "run", run)
    result = ludusavi.backup_game("Some Game")
    assert not result.success and "couldn't be run" in result.error_message


def test_timeout_is_a_failed_restore(monkeypatch):
    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 60)
    monkeypatch.setattr(ludusavi.subprocess, "run", run)
    result = ludusavi.restore_game("Some Game")
    assert not result.success and "timed out" in result.error_message


def _fake_find(monkeypatch, known: dict[tuple[str, str], dict]):
    """ludusavi find --api <flag> <value>: the games it knows for that lookup."""
    asked = []
    def run(args):
        asked.append(args[2:])
        games = known.get(tuple(args[2:]), {})
        return subprocess.CompletedProcess(args, 0 if games else 1, json.dumps({"games": games}), "")
    monkeypatch.setattr(ludusavi, "_run", run)
    return asked


def test_find_name_by_steam_id_first(monkeypatch):
    asked = _fake_find(monkeypatch, {("--steam-id", "529950"): {"12 Orbits": {"score": 1.0}}})
    assert ludusavi.find_name("12 orbits", 529950, "12 orbits") == "12 Orbits"
    assert asked == [["--steam-id", "529950"]]


def test_find_name_by_name_then_title_best_score(monkeypatch):
    asked = _fake_find(monkeypatch, {("--normalized", "the title"): {"A": {"score": 0.5}, "B": {"score": 0.9}}})
    assert ludusavi.find_name("the title", 1, "The Name") == "B"
    assert asked == [["--steam-id", "1"], ["--normalized", "The Name"], ["--normalized", "the title"]]


def test_find_name_falls_back_to_the_title(monkeypatch):
    _fake_find(monkeypatch, {})
    assert ludusavi.find_name("unknown game") == "unknown game"


def test_update_config_adds_a_prefix_made_after_startup(tmp_path, monkeypatch):
    """A game played for the first time makes its prefix: the next Ludusavi run searches it."""
    import yaml
    prefixes = tmp_path / "prefix"
    monkeypatch.setattr("paths.PROTON_PREFIXES", prefixes)
    monkeypatch.setattr("paths.SAVE_BACKUPS", tmp_path / "backups")
    monkeypatch.setattr("paths.STEAM_SANDBOXED", tmp_path / "no-steam")
    (prefixes / "Old Game" / "drive_c").mkdir(parents=True)
    ludusavi.update_config()
    (prefixes / "New Game" / "drive_c").mkdir(parents=True)
    ludusavi.update_config()
    roots = yaml.safe_load(ludusavi.LUDUSAVI_CONFIG_PATH.read_text())["roots"]
    assert {r["path"] for r in roots} == {str(prefixes / "Old Game"), str(prefixes / "New Game")}

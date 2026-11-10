"""Ludusavi wrapper: failures to even run ludusavi are reported, not raised."""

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

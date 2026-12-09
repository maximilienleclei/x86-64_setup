"""The Steam client around a game that plays online through it."""

from datetime import datetime, timedelta

import pytest

from play import steam_session as s


@pytest.fixture
def steam(tmp_path, monkeypatch):
    """A fake Steam: its wrapper records what it's asked; "running" and the log are ours to set."""
    monkeypatch.setattr(s, "PID_FILE", tmp_path / "steam.pid")
    monkeypatch.setattr(s, "CONNECTION_LOG", tmp_path / "connection_log.txt")
    monkeypatch.setattr(s, "STARTED_MARKER", tmp_path / "state/steam_started")
    monkeypatch.setattr(s, "POLL_S", 0.01)
    calls = tmp_path / "calls"
    wrapper = tmp_path / "steam"
    wrapper.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n')
    wrapper.chmod(0o755)
    state = {"running": False}
    monkeypatch.setattr(s, "running", lambda: state["running"])
    return str(wrapper), calls, state, tmp_path


def _log_on(path, when):
    path.write_text(f"[{when:%Y-%m-%d %H:%M:%S}] [Logged On, 4, 7] [U:1:1] RecvMsgClientLogOnResponse() : processing complete\n"
                    f"[{when:%Y-%m-%d %H:%M:%S}] [Logged On, 4, 7] [U:1:1] LogOff()\n")


def test_already_running_steam_is_left_alone(steam):
    wrapper, calls, state, tmp = steam
    state["running"] = True
    assert s.start(wrapper) == 0 and s.stop(wrapper) == 0
    assert not calls.exists()


def test_steam_started_silently_waited_for_and_closed_after(steam, monkeypatch):
    wrapper, calls, state, tmp = steam
    real_sleep = s.time.sleep

    def sleep(seconds):  # Steam comes up and logs on while start waits
        state["running"] = True
        _log_on(tmp / "connection_log.txt", datetime.now())
        real_sleep(seconds)
    monkeypatch.setattr(s.time, "sleep", sleep)
    assert s.start(wrapper) == 0
    assert (tmp / "state/steam_started").exists()
    s.stop(wrapper)
    import time
    for _ in range(100):
        if calls.exists() and len(calls.read_text().splitlines()) == 2:
            break
        time.sleep(0.01)
    assert calls.read_text().splitlines() == ["-silent", "-shutdown"]
    assert not (tmp / "state/steam_started").exists()


def test_an_old_log_on_doesnt_count(steam):
    wrapper, calls, state, tmp = steam
    _log_on(tmp / "connection_log.txt", datetime.now() - timedelta(hours=1))
    assert not s.logged_on_since(datetime.now() - timedelta(minutes=1))
    assert s.start(wrapper, wait_s=0.05) == 0  # Gives up waiting, the game starts anyway


def test_only_the_log_on_answer_counts(steam):
    wrapper, calls, state, tmp = steam
    (tmp / "connection_log.txt").write_text(
        f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [Logged On, 4, 7] [U:1:1] LogOff()\n")
    assert not s.logged_on_since(datetime.now() - timedelta(minutes=1))

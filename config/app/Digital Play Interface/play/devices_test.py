"""play.devices and play.remote: each machine's Home, and jobs on another one."""

import json
import os
import shlex
import stat
import sys
import threading
from pathlib import Path

import pytest

import paths
from play import devices, remote, storage


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Today's layout in tmp_path: the library in it, the devices folder in Proton Drive's."""
    library = tmp_path / "consume/play/digital/content"
    (library / "19851120 Windows").mkdir(parents=True)
    monkeypatch.setattr(paths, "HOME", tmp_path)
    monkeypatch.setattr(paths, "CLOUD_ROOT", tmp_path)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", library)
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(devices, "STATUS_DIR", tmp_path / "consume/play/digital/devices")
    monkeypatch.setattr(devices, "this_host", lambda: "legion")
    return tmp_path


def _put(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_this_machine_publishes_its_home_games_once_and_again_when_they_change(home):
    windows = paths.CLOUD_CONTENT / "19851120 Windows"
    _put(windows / "Overcooked/oc.exe", "12345")
    _put(windows / ".Half-Life.partial/hl.exe", "being copied")  # Not a game yet
    device = devices.publish()
    assert device.games == {"19851120 Windows/Overcooked": 5} and device.layout == devices.LAYOUT
    written = (devices.STATUS_DIR / "legion.json").stat().st_mtime_ns
    assert devices.publish() == device  # Nothing changed: nothing written (Proton Drive uploads each write)
    assert (devices.STATUS_DIR / "legion.json").stat().st_mtime_ns == written
    _put(windows / "Celeste/c.exe", "12")
    assert set(devices.publish().games) == {"19851120 Windows/Overcooked", "19851120 Windows/Celeste"}
    assert devices.others() == []  # Its own isn't another's


def test_a_machine_on_the_layout_before_says_so_and_is_never_used(home, monkeypatch):
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)
    monkeypatch.setattr(devices, "this_host", lambda: "deck")
    devices.publish()
    deck = devices.read("deck")
    assert deck.layout == 1 and not deck.usable
    with pytest.raises(storage.JobError):
        devices.copy_to("deck", home, deck, "19851120 Windows", lambda f, t: None, threading.Event())


def _fake_ssh(tmp_path: Path, monkeypatch) -> list[list[str]]:
    """ssh that runs the command here (the other machine is this one, its library the same
    folder); rsync's -e ssh too."""
    calls = []
    script = tmp_path / "bin/ssh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n"
                      "while [ \"${1#-}\" != \"$1\" ]; do [ \"$1\" = -o ] && shift; shift; done\n"
                      "shift\n"  # The host
                      "exec sh -c \"$*\"\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{script.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(devices, "SSH", [str(script)])
    monkeypatch.setattr(devices, "REMOTE_INTERFACE", Path(__file__).resolve().parents[1])
    monkeypatch.setattr(devices, "REMOTE_PYTHON", Path(sys.executable))
    real_run = storage._run

    def run(cmd, on_line, cancel, **kwargs):
        calls.append(cmd)
        return real_run(cmd, on_line, cancel, **kwargs)
    monkeypatch.setattr(storage, "_run", run)
    return calls


def test_a_job_there_reports_its_progress_and_its_error(home, tmp_path, monkeypatch):
    _fake_ssh(tmp_path, monkeypatch)
    # The other machine's interface knows nothing of this test's paths: what it answers is its own
    with pytest.raises(storage.JobError, match="On desktop"):
        devices.remote("desktop", ["no-such-action"], lambda f, t: None, threading.Event())


def test_remote_refuses_what_is_not_a_game_of_its_library_and_its_cloud_games(home, monkeypatch, capsys):
    monkeypatch.setattr(remote.devices, "publish", lambda: None)
    for args in (["delete", str(home / ".ssh")], ["delete", str(paths.CLOUD_CONTENT)],
                 ["delete", str(paths.CLOUD_CONTENT / "19851120 Windows/x/y")], ["prepare", str(home / "app/x")]):
        assert remote.main(args) == 1, args
    _put(paths.CLOUD_CONTENT / "19851120 Windows/Half-Life/hl.exe")
    monkeypatch.setattr(remote.proton_drive, "in_cloud", lambda path: True)
    monkeypatch.setattr(remote.proton_drive, "rel", str)
    assert remote.main(["delete", str(paths.CLOUD_CONTENT / "19851120 Windows/Half-Life")]) == 1
    assert (paths.CLOUD_CONTENT / "19851120 Windows/Half-Life/hl.exe").exists()  # In Proton Drive: never deleted
    errors = [json.loads(line)["error"] for line in capsys.readouterr().out.splitlines()]
    assert "unsync it instead" in errors[-1]


def test_remote_refuses_everything_on_the_layout_before(home, monkeypatch, capsys):
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)
    monkeypatch.setattr(remote.devices, "publish", lambda: None)
    assert remote.main(["publish"]) == 1
    assert "layout before" in capsys.readouterr().out


def test_a_copy_to_another_machine_and_back(home, tmp_path, monkeypatch):
    """copy_to and copy_from through rsync and remote.py, the other machine being this one."""
    _fake_ssh(tmp_path, monkeypatch)
    monkeypatch.setenv("HOME", str(home))
    source = tmp_path / "drive/19851120 Windows/Overcooked"
    _put(source / "oc.exe", "game")
    _put(source / "data/level.dat", "level")
    device = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {})
    monkeypatch.setattr(devices, "REMOTE_HOME", home)
    # remote.py there runs with the other machine's paths: this test's, which a script gives it
    other = tmp_path / "other_machine.py"
    other.write_text(
        "import sys\nfrom pathlib import Path\nimport paths\n"
        f"paths.CLOUD_ROOT = paths.HOME = Path({str(home)!r})\n"
        f"paths.CLOUD_CONTENT = Path({str(paths.CLOUD_CONTENT)!r})\npaths.HOME_IS_PROTON_DRIVE = True\n"
        "from play import devices, remote\ndevices.publish = lambda: None\nsys.exit(remote.main(sys.argv[1:]))\n")
    monkeypatch.setattr(devices, "remote_command", lambda *args: " ".join(shlex.quote(a) for a in (
        "env", f"PYTHONPATH={devices.REMOTE_INTERFACE}", sys.executable, str(other), *args)))
    dest = devices.copy_to("desktop", source, device, "19851120 Windows", lambda f, t: None, threading.Event())
    assert dest == paths.CLOUD_CONTENT / "19851120 Windows/Overcooked"
    assert (dest / "data/level.dat").read_text() == "level"
    assert not list((paths.CLOUD_CONTENT / "19851120 Windows").glob(".*"))  # No hidden copy left

    back = tmp_path / "back/19851120 Windows"
    loc = storage.Location("SSD", "nvme", back, back.parent)
    device = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {"19851120 Windows/Overcooked": 9})
    copied = devices.copy_from("desktop", device, "19851120 Windows", "Overcooked", loc, lambda f, t: None,
                               threading.Event())
    assert (copied / "oc.exe").read_text() == "game" and not list(back.glob(".*"))

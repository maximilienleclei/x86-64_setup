import threading
from pathlib import Path

import pytest

from play import launchers, proton, storage

ANKAMA = launchers.LAUNCHERS["Ankama Launcher"]


def test_a_game_comes_with_the_launcher_its_source_names():
    assert launchers.of("Ankama Launcher ") is ANKAMA
    assert launchers.of("Proton Drive") is None and launchers.of("") is None


def test_play_starts_the_launcher_in_the_prefix_its_games_share(tmp_path, monkeypatch):
    monkeypatch.setattr(proton, "newest", lambda: "GE-Proton11-19")
    exe = tmp_path / "Dofus 3.0" / ANKAMA.exe
    exe.parent.mkdir(parents=True)
    exe.touch()
    config = launchers.config(ANKAMA, [str(tmp_path / "Dofus Retro"), str(tmp_path / "Dofus 3.0")])
    assert config.executable_path == str(exe) and config.proton_version == "GE-Proton11-19"
    assert Path(config.proton_prefix).name == "Ankama Launcher"
    assert launchers.config(ANKAMA, [str(tmp_path / "Dofus Retro")]) is None


class _Setup:
    """Ankama's setup, as served: a few bytes."""

    def __init__(self, *_args, **_kwargs):
        pass

    def __enter__(self):
        import io
        return io.BytesIO(b"MZ setup")

    def __exit__(self, *_):
        pass


@pytest.fixture
def proton_here(monkeypatch):
    monkeypatch.setattr(proton, "newest", lambda: "GE-Proton11-19")
    monkeypatch.setattr(proton, "executable", lambda _: "/proton/GE-Proton11-19/proton")
    monkeypatch.setattr("play.emulator.which_wrapper", lambda name: f"/usr/local/bin/{name}")
    monkeypatch.setattr(launchers.urllib.request, "urlopen", _Setup)


def test_the_launchers_setup_runs_silently_through_proton_with_network(tmp_path, monkeypatch, proton_here):
    runs = []

    def run(cmd, _on_line, _cancel, env=None):
        runs.append((cmd, env))
        exe = Path(cmd[1]) / ANKAMA.exe
        exe.parent.mkdir(parents=True)
        exe.touch()
        return 0
    monkeypatch.setattr(storage, "_run", run)
    dest = tmp_path / "Windows" / "Dofus 3.0"
    assert launchers.install(ANKAMA, dest, lambda *_: None, threading.Event()) == dest
    (cmd, env), = runs
    assert cmd[:3] == ["/usr/local/bin/x86-64-setup-umu-online", str(dest), str(dest / "setup.exe")]
    assert cmd[3:] == ["/S", "/D=" + launchers.windows_path(dest / "Ankama Launcher")]
    assert env["WINEPREFIX"] == str(ANKAMA.prefix) and env["PROTONPATH"] == "/proton/GE-Proton11-19"
    assert not (dest / "setup.exe").exists() and (dest / ANKAMA.exe).is_file()


def test_a_setup_that_installs_nothing_leaves_no_folder(tmp_path, monkeypatch, proton_here):
    monkeypatch.setattr(storage, "_run", lambda *args, **kwargs: 0)
    dest = tmp_path / "Dofus 3.0"
    with pytest.raises(storage.JobError, match="without installing it"):
        launchers.install(ANKAMA, dest, lambda *_: None, threading.Event())
    assert not dest.exists()


def test_windows_sees_the_folder_on_z():
    assert launchers.windows_path(Path("/home/max/mnt/USB_SSD_1000GB/Dofus 3.0")) == \
        "Z:\\home\\max\\mnt\\USB_SSD_1000GB\\Dofus 3.0"

"""Which Proton build a game plays with (play/proton.py) and its prefix between two builds (play/proton_prefix.py)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import paths
from play import proton, proton_prefix
from play.proton import FAILED_SECONDS, PROVEN_SECONDS, Choice

V2, V12, V19 = "GE-Proton11-2-x86_64", "GE-Proton11-12-x86_64", "GE-Proton11-19-x86_64"


def _install(*names):
    for name in names:
        (paths.PROTON_VERSIONS / name).mkdir(parents=True, exist_ok=True)
        (paths.PROTON_VERSIONS / name / "proton").touch()


def _prefix(path: Path, build: str, tag: str) -> Path:
    for file in ("drive_c/windows/system32/a.dll", "system.reg", "userdef.reg", "version", "tracked_files"):
        (path / file).parent.mkdir(parents=True, exist_ok=True)
        (path / file).write_text(tag)
    (path / "config_info").write_text(f"11.0-100\n/home/max/app/Proton/version/{build}/files/share/fonts/\n")
    return path


def test_builds_are_numbers_and_names_exact():
    assert proton.newest() is None and proton.choice("g") == Choice()
    _install(V2, V12, "GE-Proton9-20")
    (paths.PROTON_VERSIONS / "not-a-build").mkdir()
    assert proton.installed() == ["GE-Proton9-20", V2, V12]
    assert proton.find("GE-Proton11-12") == proton.find(V12) == V12
    assert proton.find("GE-Proton11-1") is None and proton.find(None) is None  # Not the start of another's name
    assert proton.executable("GE-Proton11-2") == str(paths.PROTON_VERSIONS / V2 / "proton")
    assert proton.label(V12) == "GE-Proton 11-12"


def test_newest_unless_put_back():
    _install(V12)
    proton.record_run("g", V12, PROVEN_SECONDS)
    assert proton.choice("g") == Choice(V12, None, V12, proven=True)  # Nothing to go back to
    _install(V19)
    assert proton.choice("g") == Choice(V19, V12, V19)
    proton.record_run("g", V19, PROVEN_SECONDS)          # (Ran long, but the player may still see something wrong)
    assert proton.choice("g") == Choice(V19, V12, V19, proven=True)
    proton.choose("g", V12)
    assert proton.choice("g") == Choice(V19, V12, V12, proven=True) and proton.choice("g").changed
    assert proton.choice("other") == Choice(V19, None, V19)
    proton.choose("g", V19)                              # The newest: later ones too
    _install("GE-Proton11-20-x86_64")
    assert proton.choice("g") == Choice("GE-Proton11-20-x86_64", V19, "GE-Proton11-20-x86_64")


def test_a_suggested_build_that_is_the_newest_adds_nothing():
    _install(V12, V19)
    same, older = proton.Suggestion(9, 10, "GE-Proton11-19"), proton.Suggestion(9, 10, "GE-Proton11-12")
    assert proton.choice("g", suggested=(same, older)).suggested == (older,)
    proton.choose("g", "GE-Proton11-19")
    assert not proton.choice("g").changed


def test_a_build_gone_is_not_offered():
    _install(V12, V19)
    proton.record_run("g", V2, PROVEN_SECONDS)
    proton.choose("g", V2)
    assert proton.choice("g") == Choice(V19, None, V19, missing=V2)  # (It plays with the newest)


def test_closing_right_after_starting():
    _install(V12, V19)
    proton.record_run("g", V12, PROVEN_SECONDS)
    proton.record_run("g", V19, FAILED_SECONDS - 1)
    assert proton.choice("g") == Choice(V19, V12, V19, failed=True)
    proton.choose("g", V12)
    assert not proton.choice("g").failed
    proton.record_run("g", V12, 5)                       # It worked with that one: closed on purpose
    assert not proton.choice("g").failed
    proton.record_run("g", V19, 5 * 60)                  # Neither: says nothing
    assert proton.choice("g") == Choice(V19, V12, V12, proven=True)


def test_a_game_closing_right_after_starting_with_optiscaler_starts_without_it():
    _install(V19)
    proton.record_run("g", V19, PROVEN_SECONDS, optiscaler=True)
    assert not proton.refused_optiscaler("g")
    proton.record_run("g", V19, FAILED_SECONDS - 1)                   # Without it: says nothing of it
    assert not proton.refused_optiscaler("g")
    proton.record_run("g", V19, FAILED_SECONDS - 1, optiscaler=True)
    assert proton.refused_optiscaler("g")
    proton.choose("g", None)                                          # The Proton button: tried again
    assert not proton.refused_optiscaler("g")


def test_a_game_played_before_this_was_kept(tmp_path):
    _install(V12, V19)
    prefix = _prefix(tmp_path / "prefix/G", V12, "old")
    assert proton.choice("g", prefix).previous == V12
    proton.record_run("g", V19, 5 * 60, before=V12)      # Its prefix names the new build now
    _prefix(prefix, V19, "new")
    assert proton.choice("g", prefix).previous == V12


def test_going_back_restores_windows_and_keeps_the_saves(tmp_path):
    prefix, kept = _prefix(tmp_path / "prefix/G", V12, "old"), tmp_path / "prefix_kept/G"
    save, registry = prefix / "drive_c/users/steamuser/save", prefix / "user.reg"
    save.parent.mkdir(parents=True)
    save.write_text("1"), registry.write_text("1")
    proton_prefix.prepare(prefix, V12, kept)
    assert not kept.exists()                             # The same build: nothing to do
    proton_prefix.prepare(prefix, V19, kept)
    assert sorted(p.name for p in kept.iterdir()) == [V12]
    _prefix(prefix, V19, "new")                          # What Proton does
    save.write_text("2"), registry.write_text("2")
    (prefix / "drive_c/windows/new.dll").touch()
    proton_prefix.prepare(prefix, V12, kept)
    assert proton.version_in(prefix) == V12 and (prefix / "system.reg").read_text() == "old"
    assert (prefix / "drive_c/windows/system32/a.dll").read_text() == "old"
    assert not (prefix / "drive_c/windows/new.dll").exists() and not (prefix / proton_prefix.STAGING).exists()
    assert save.read_text() == registry.read_text() == "2"
    proton_prefix.prepare(prefix, V19, kept)             # To the newer again: it upgrades what's there
    assert (prefix / "system.reg").read_text() == "old"


def test_going_back_stopped_halfway_is_done_again(tmp_path, monkeypatch):
    prefix, kept = _prefix(tmp_path / "prefix/G", V12, "old"), tmp_path / "prefix_kept/G"
    proton_prefix.prepare(prefix, V19, kept)
    _prefix(prefix, V19, "new")
    rename = Path.rename

    def stop(self, target):
        if self.name == "userdef.reg":
            raise OSError("stopped")
        return rename(self, target)
    monkeypatch.setattr(Path, "rename", stop)
    with pytest.raises(OSError):
        proton_prefix.prepare(prefix, V12, kept)
    monkeypatch.setattr(Path, "rename", rename)
    proton_prefix.prepare(prefix, V12, kept)
    assert proton.version_in(prefix) == V12 and (prefix / "userdef.reg").read_text() == "old"
    assert (kept / V19 / "system.reg").read_text() == "new"  # Not the half-made one


def test_a_first_start_makes_the_prefix_folder(tmp_path, monkeypatch):
    prefix = tmp_path / "prefix/G"
    monkeypatch.setenv("WINEPREFIX", str(prefix))
    monkeypatch.setenv("PROTONPATH", str(tmp_path / V19))
    assert proton_prefix.main() == 0
    assert prefix.is_dir() and not any(prefix.iterdir())


def test_only_a_few_copies_are_kept(tmp_path):
    prefix, kept = tmp_path / "prefix/G", tmp_path / "prefix_kept/G"
    for n in range(1, 7):
        _prefix(prefix, f"GE-Proton11-{n}-x86_64", str(n))
        proton_prefix.prepare(prefix, f"GE-Proton11-{n + 1}-x86_64", kept)
    assert sorted(p.name for p in kept.iterdir()) == ["GE-Proton11-5-x86_64", "GE-Proton11-6-x86_64"]


def test_the_game_starts_whatever_happens(tmp_path):
    script = Path(proton_prefix.__file__)
    env = {"HOME": os.environ.get("HOME", str(tmp_path)), "PATH": os.environ["PATH"]}
    assert subprocess.run([sys.executable, script], env=env, capture_output=True).returncode == 0
    prefix = _prefix(tmp_path / "prefix/G", V12, "old")
    result = subprocess.run([sys.executable, script], capture_output=True, text=True,
                            env={**env, "WINEPREFIX": str(prefix), "PROTONPATH": f"/x/{V19}"})
    assert result.returncode == 0 and (tmp_path / "prefix_kept/G" / V12 / "system.reg").exists(), result.stderr


def test_a_failed_start_says_why_and_what_may_help():
    from play.crash_log import Diagnosis
    _install(V12, V19)
    said = Diagnosis("It crashed.", ("PROTON_USE_WINED3D=1", "PROTON_NO_FSYNC=1"))
    assert not proton.choice("g").proven and not proton.choice("g").others
    proton.record_run("g", V19, FAILED_SECONDS - 1, diagnose=lambda: said)
    choice = proton.choice("g")
    assert choice.failed and choice.others and choice.why == "It crashed." and choice.guesses == said.guesses
    proton.choose("g", None, ("PROTON_USE_WINED3D=1",))
    assert proton.choice("g").why == "" and proton.choice("g").guesses == ()  # Being tried
    proton.record_run("g", V19, FAILED_SECONDS - 1, diagnose=lambda: said)
    proton.choose("g", None)
    proton.record_run("g", V19, FAILED_SECONDS - 1, diagnose=lambda: said)
    assert proton.choice("g").guesses == ("PROTON_NO_FSYNC=1",)  # The other one didn't help
    proton.record_run("g", V19, PROVEN_SECONDS, diagnose=lambda: pytest.fail("It ran"))
    assert proton.choice("g").proven and not proton.choice("g").why

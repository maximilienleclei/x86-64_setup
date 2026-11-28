"""A Proton game's install scripts, run as Steam would before its first launch."""

import subprocess
import sys

from play import install_scripts as s

GAME_SCRIPT = r'''"installscript"
{
	"Registry"
	{
		"HKEY_LOCAL_MACHINE\\SOFTWARE\\Gearbox Software\\Borderlands"
		{
			"string" { "InstallFolder"		"%INSTALLDIR%\\Binaries" }
		}
	}
	"run process"
	{
		"MSVC Redistributables"
		{
			"process 1"		"%INSTALLDIR%\\Prerequisites\\vcredist_x86.exe"
			"command 1"		"/q"
		}
		"PhysX Version"
		{
			"HasRunKey"		"HKEY_LOCAL_MACHINE\\SOFTWARE\\AGEIA Technologies"
			"process 1"		"%INSTALLDIR%\\Prerequisites\\PhysX.exe"
			"command 1"		"/quiet"
			"MinimumHasRunValue"		"81029"
		}
		"AMDCPU"
		{
			"process 1"		"%INSTALLDIR%\\Prerequisites\\amdcpusetup.exe"
			"Requirement_OS" { "OSType"		"Windows XP" }
		}
	}
}
"kvsignatures"
{
	"installscript"		"5e3b"
}
'''

DOTNET_SCRIPT = r'''"InstallScript"
{
	"Run Process"
	{
		"4.8"
		{
			"HasRunKey"		"HKEY_LOCAL_MACHINE\\Software\\Valve\\Steam\\Apps\\CommonRedist\\.NET\\4.8"
			"process 1"		"%INSTALLDIR%\\_CommonRedist\\DotNet\\4.8\\noop.cmd"
			"Requirement_OS" { "OSType"		"Windows XP" }
		}
		"4.8"
		{
			"HasRunKey"		"HKEY_LOCAL_MACHINE\\Software\\Valve\\Steam\\Apps\\CommonRedist\\.NET\\4.8"
			"process 1"		"%INSTALLDIR%\\_CommonRedist\\DotNet\\4.8\\Microsoft .NET Framework 4.8.cmd"
		}
	}
}
{
}
'''

VCREDIST_SCRIPT = r'''"installscript"
{
	"Run Process"
	{
		"x64"
		{
			"hasrunkey"		"HKEY_LOCAL_MACHINE\\Software\\Valve\\Steam\\Apps\\CommonRedist\\vcredist\\2010"
			"process 1"		"msiexec"
			"command 1"		"/i \"%INSTALLDIR%\\_CommonRedist\\x.msi\" /quiet"
			"requirement_os" { "is64bitwindows"		"1" }
		}
	}
}
'''

# What Proton presets in a new prefix (Wine provides .NET)
SYSTEM_REG = '''WINE REGISTRY Version 2

[Software\\\\Wow6432Node\\\\Valve\\\\Steam\\\\Apps\\\\CommonRedist\\\\.NET\\\\4.8] 1793687164
#time=1dd6b5c341f0ac4
"4.8"=dword:00000001
'''


def _game(tmp_path):
    game = tmp_path / "games/Border lands"
    (game / "_CommonRedist/DotNet/4.8").mkdir(parents=True)
    (game / "installscript.vdf").write_text(GAME_SCRIPT)
    (game / "_CommonRedist/DotNet/4.8/installscript.vdf").write_text(DOTNET_SCRIPT)
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "system.reg").write_text(SYSTEM_REG)
    return game, prefix


def test_parse_keeps_repeated_keys_and_ignores_case():
    root = s.parse_vdf(DOTNET_SCRIPT)
    entries = s.get(s.get(root, "installscript"), "run process")
    assert [name for name, _ in entries] == ["4.8", "4.8"]
    assert s.get(entries[1][1], "process 1").endswith("Microsoft .NET Framework 4.8.cmd")


def test_plan_runs_what_steam_would(tmp_path):
    game, prefix = _game(tmp_path)
    writes, commands = s.plan(game / "installscript.vdf", game, prefix)
    folder = "Z:" + str(game).replace("/", "\\")
    assert commands == [
        f'start "" /wait "{folder}\\Prerequisites\\vcredist_x86.exe" /q',
        f'start "" /wait "{folder}\\Prerequisites\\PhysX.exe" /quiet',
    ]  # Not the Windows XP one
    assert ("HKEY_LOCAL_MACHINE\\SOFTWARE\\Gearbox Software\\Borderlands", "string", "InstallFolder",
            f"{folder}\\Binaries") in writes
    assert ("HKEY_LOCAL_MACHINE\\SOFTWARE\\AGEIA Technologies", "dword", "PhysX Version", "81029") in writes
    reg = s.reg_file(writes)
    assert "[HKEY_LOCAL_MACHINE\\SOFTWARE\\Wow6432Node\\Gearbox Software\\Borderlands]" in reg
    assert '"PhysX Version"=dword:00013c85' in reg


def test_what_the_prefix_has_already_is_skipped(tmp_path):
    game, prefix = _game(tmp_path)
    assert s.plan(game / "_CommonRedist/DotNet/4.8/installscript.vdf", game, prefix) == ([], [])
    (prefix / "system.reg").write_text(SYSTEM_REG + '\n[Software\\\\Wow6432Node\\\\AGEIA Technologies] 1\n'
                                       '"PhysX Version"=dword:00013c85\n')
    _, commands = s.plan(game / "installscript.vdf", game, prefix)
    assert not any("PhysX" in c for c in commands)


def test_msiexec_and_64_bit_requirement(tmp_path):
    game, prefix = _game(tmp_path)
    script = game / "vc.vdf"
    script.write_text(VCREDIST_SCRIPT)
    _, commands = s.plan(script, game, prefix)
    assert commands == [f'start "" /wait "msiexec" /i "{"Z:" + str(game).replace("/", chr(92))}\\_CommonRedist\\x.msi" /quiet']


def _wrapper(tmp_path):
    """A sandbox wrapper that records what it's asked to run."""
    log = tmp_path / "wrapper.log"
    wrapper = tmp_path / "wrapper"
    wrapper.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\n')
    wrapper.chmod(0o755)
    return str(wrapper), log


def test_runs_once_in_one_session_and_again_when_a_script_changes(tmp_path, monkeypatch):
    game, prefix = _game(tmp_path)
    wrapper, log = _wrapper(tmp_path)
    s.run(wrapper, game, prefix)
    assert log.read_text().splitlines() == [f"{game} cmd /c C:\\installscripts\\run.cmd"]
    batch = (prefix / s.WORK_DIR / "run.cmd").read_text()
    assert "vcredist_x86.exe" in batch and "PhysX.exe" in batch and ".NET" not in batch
    assert batch.splitlines()[-1].startswith('regedit /S "C:\\installscripts\\steam.reg"')
    s.run(wrapper, game, prefix)  # Nothing new: no session
    assert len(log.read_text().splitlines()) == 1
    (game / "installscript.vdf").write_text(GAME_SCRIPT.replace("/q", "/quiet"))  # An update
    s.run(wrapper, game, prefix)
    assert len(log.read_text().splitlines()) == 2


def test_a_new_prefix_is_made_first(tmp_path):
    game, prefix = _game(tmp_path)
    (prefix / "system.reg").unlink()
    wrapper, log = _wrapper(tmp_path)
    s.run(wrapper, game, prefix)
    assert log.read_text().splitlines()[0] == f"{game} cmd /c exit"


def test_never_keeps_the_game_from_starting(tmp_path, monkeypatch):
    monkeypatch.setenv("WINEPREFIX", str(tmp_path / "prefix"))
    result = subprocess.run([sys.executable, str(s.__file__), "/nonexistent/wrapper", str(tmp_path / "missing")],
                            capture_output=True, text=True)
    assert result.returncode == 0

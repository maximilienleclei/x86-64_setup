"""Starting a Steam game as Steam starts it: its launch entries, kept, applied to its config."""

from play import steam_launch
from play.config import LaunchConfig, LaunchType

INFO = '''
"420530"
{
	"common"
	{
		"name"		"OneShot"
	}
	"config"
	{
		"launch"
		{
			"0"
			{
				"executable"		"steamshim.exe"
				"type"		"default"
				"config"
				{
					"oslist"		"windows"
				}
			}
			"1"
			{
				"executable"		"Oneshot.app"
				"type"		"none"
				"config"
				{
					"oslist"		"macos"
				}
			}
			"2"
			{
				"executable"		"bin\\\\Server.exe"
				"type"		"server"
			}
			"3"
			{
				"executable"		"Bin\\\\Game.exe"
				"arguments"		"-skiplauncher -lang \\"en\\""
				"workingdir"		"Bin"
				"type"		"option1"
			}
		}
	}
}
"9"
{
}
'''


def test_the_windows_entries_the_default_first_servers_and_other_systems_left_out():
    found = steam_launch.entries(INFO, 420530)
    assert [e["executable"] for e in found] == ["steamshim.exe", "Bin\\Game.exe"]
    assert found[1]["workingdir"] == "Bin" and steam_launch.arguments(found[1]["arguments"]) == ["-skiplauncher", "-lang", "en"]
    assert steam_launch.entries(INFO, 1234) is None  # Not in the output: not known


def test_kept_then_applied_to_a_config_whose_exe_was_guessed(tmp_path, monkeypatch):
    monkeypatch.setattr(steam_launch.paths, "STEAM_LAUNCHES", tmp_path / "steam_launch.json")
    steam_launch.remember(INFO, [420530])
    assert steam_launch.known(420530)[0]["executable"] == "steamshim.exe"
    folder = tmp_path / "OneShot"
    folder.mkdir()
    for name in ("oneshot.exe", "SteamShim.exe"):
        (folder / name).write_bytes(b"x")
    guessed = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=420530, executable_path=str(folder / "oneshot.exe"))
    started = steam_launch.apply(guessed, [str(folder)])
    assert started.executable_path == str(folder / "SteamShim.exe")  # (Windows' letter case: any)


def test_the_next_entry_when_the_first_isnt_there_with_its_arguments_and_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(steam_launch.paths, "STEAM_LAUNCHES", tmp_path / "steam_launch.json")
    steam_launch.remember(INFO, [420530])
    folder = tmp_path / "Game"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin/game.exe").write_bytes(b"x")
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=420530, executable_path=str(folder / "x.exe"))
    started = steam_launch.apply(config, [str(folder)])
    assert started.executable_path == str(folder / "bin/game.exe")
    assert started.working_dir == str(folder / "bin") and started.arguments == '-skiplauncher -lang "en"'


def test_an_exe_picked_by_hand_elsewhere_and_a_game_steam_doesnt_know_are_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(steam_launch.paths, "STEAM_LAUNCHES", tmp_path / "steam_launch.json")
    steam_launch.remember(INFO, [420530, 9])
    assert steam_launch.known(9) == []
    elsewhere = tmp_path / "mine.exe"
    elsewhere.write_bytes(b"x")
    folder = tmp_path / "OneShot"
    folder.mkdir()
    (folder / "steamshim.exe").write_bytes(b"x")
    by_hand = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=420530, executable_path=str(elsewhere))
    assert steam_launch.apply(by_hand, [str(folder)]) is by_hand
    unknown = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=9, executable_path=str(folder / "steamshim.exe"))
    assert steam_launch.apply(unknown, [str(folder)]) is unknown


def test_the_command_runs_in_its_folder_with_steams_arguments(tmp_path):
    folder = tmp_path / "Game"
    (folder / "bin").mkdir(parents=True)
    config = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(folder / "bin/game.exe"),
                          arguments="-skiplauncher", working_dir=str(folder))
    command = config.get_command(str(folder))
    assert f"cd {folder} && ./bin/game.exe -skiplauncher" in command
    saved = LaunchConfig.from_dict(config.to_dict())
    assert saved.arguments == "-skiplauncher" and saved.working_dir == str(folder)


def test_an_entry_for_the_default_branch_first_and_a_betas_last():
    info = '''
"220"
{
	"config"
	{
		"launch"
		{
			"0"
			{
				"executable"		"hl2.exe"
				"arguments"		"-steam -game hl2_complete"
				"workingdir"		"bin"
				"config"
				{
					"oslist"		"windows"
					"BetaKey"		"default"
				}
			}
			"3"
			{
				"executable"		"hl2.exe"
				"arguments"		"-steam -game hl2"
				"config"
				{
					"oslist"		"windows"
					"BetaKey"		"steam_legacy"
				}
			}
		}
	}
}
'''
    found = steam_launch.entries(info, 220)
    assert found[0] == {"executable": "hl2.exe", "arguments": "-steam -game hl2_complete", "workingdir": "bin"}
    assert found[1]["arguments"] == "-steam -game hl2"  # Another branch's: last (some games list only such)

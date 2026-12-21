"""Why a game closed, out of real logs of small programs made to fail (testdata/proton_log, GE-Proton 11-19)."""

from pathlib import Path

import pytest

from play import crash_log, proton_options

LOGS = Path(__file__).parent / "testdata" / "proton_log"
LOADED = 'c0:trace:loaddll:build_module Loaded L"{}" at {}: native\n'


def _said(name):
    return crash_log.diagnose((LOGS / f"{name}.log").read_text())


@pytest.mark.parametrize("name, why, guesses", [
    ("MISS", "mfc140u.dll (Microsoft Visual C++)", ()),                                      # A file it needs isn't there
    ("CRASH", "crashed, in its own code", ("PROTON_NO_FSYNC=1",)),                           # Writes where it can't
    ("QUIET", "closed by itself, without an error.", ("PROTON_NO_FSYNC=1",)),                # Just ends
    ("D11", "crashed, in its own code", ("PROTON_USE_WINED3D=1", "PROTON_NO_FSYNC=1")),      # The same, once DirectX 11 runs
    ("D11-novk", "graphics didn't start", ("PROTON_USE_WINED3D=1",)),                        # No Vulkan driver
    ("D12", "crashed, in its own code", ("VKD3D_CONFIG=nodxr", "PROTON_NO_FSYNC=1")),
])
def test_real_logs(name, why, guesses):
    said = _said(name)
    assert why in said.why and said.guesses == guesses and all(map(proton_options.known, guesses))


def _log(*files, tail=""):
    return "".join(LOADED.format(f.replace("\\", "\\\\"), a) for f, a in files) + tail


def test_what_it_crashed_in():
    crash = "wine: Unhandled page fault on read access\nBacktrace:\n=>0 0x7b in ntdll (+0x1)\n  1 0x7c in {} (+0x2)\n"
    for file, part in (("d3d11", "in its graphics"), ("winegstreamer", "in its video"), ("xaudio2_7", "in its sound"),
                       ("steamclient64", "in Steam"), ("game", "in its own code")):
        assert part in crash_log.diagnose(_log((r"S:\g\game.exe", "0000000140000000"), tail=crash.format(file))).why


def test_guesses_by_engine():
    unreal = _log((r"S:\g\Game-Win64-Shipping.exe", "0000000140000000"), (r"C:\windows\system32\d3d12.dll", "00006FFFFD320000"))
    assert crash_log.diagnose(unreal).guesses[:2] == ("-dx11", "VKD3D_CONFIG=nodxr")
    old = _log((r"S:\g\old.exe", "00400000"), (r"C:\windows\system32\d3d9.dll", "7A5C0000"))
    assert crash_log.diagnose(old).guesses == ("PROTON_USE_WINED3D=1", "PROTON_USE_WOW64=1", "PROTON_NO_FSYNC=1")


def test_steam_anti_cheat_and_no_start_at_all():
    game = (r"S:\g\game.exe", "0000000140000000")
    assert "Wi-Fi button" in crash_log.diagnose(_log(game, (r"S:\g\EOSSDK-Win64.dll", "0000000180000000"))).why
    assert "anti-cheat" in crash_log.diagnose(_log(game, (r"S:\g\EasyAntiCheat_x64.dll", "0000000180000000"))).why
    assert "never ran" in crash_log.diagnose("Traceback (most recent call last):\n  umu\n").why
    assert "never ran" in crash_log.diagnose("").why


def test_the_failed_log_is_kept(tmp_path):
    (tmp_path / "g.log").write_text((LOGS / "MISS.log").read_text())
    assert "mfc140u" in crash_log.examine(tmp_path / "g.log").why and (tmp_path / "g.failed.log").exists()
    assert crash_log.examine(tmp_path / "none.log") is None

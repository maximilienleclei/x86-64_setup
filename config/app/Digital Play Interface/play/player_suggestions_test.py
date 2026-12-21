"""Players' suggestions: which options are taken from a report, what stands out, the reports read piece by piece."""

import io
import json
import tarfile

import paths
from play import player_suggestions as ps, proton, proton_options
from play.config import LaunchConfig

DAY = 86400
NOW = 2000 * DAY


def _report(app, options="", build="", gpu="AMD Radeon RX 7900", days=0, verdict="yes"):
    return {"app": {"steam": {"appId": str(app)}}, "timestamp": NOW - days * DAY, "systemInfo": {"gpu": gpu},
            "responses": {"verdict": verdict, "launchOptions": options, "customProtonVersion": build}}


def test_options_that_cannot_go_together():
    clash = proton_options.clash
    assert clash("VKD3D_CONFIG=nodxr", "VKD3D_CONFIG=descriptor_heap") and clash("-dx11", "-vulkan")
    assert clash("PROTON_NO_D3D11=1", "-d3d11") and clash("-dx11", "PROTON_NO_D3D11=1")
    assert not clash("PROTON_USE_WOW64=1", "PROTON_NO_FSYNC=1") and not clash("--launcher-skip", "-dx11")
    assert not clash("PROTON_NO_D3D10=1", "-dx11") and not clash("-dx11", "-dx11")


def test_only_known_harmless_options():
    found = proton_options.found_in
    assert found('PROTON_NO_FSYNC=1 mangohud %command% -DX11 -high') == {"PROTON_NO_FSYNC=1", "-dx11"}
    assert found("VKD3D_CONFIG=nodxr,dxr %command%") == found("VKD3D_CONFIG=dxr,nodxr %command%")
    assert found('PROTON_NO_FSYNC="1" %command%') == {"PROTON_NO_FSYNC=1"}
    assert found("LD_PRELOAD=/tmp/x.so PROTON_NO_FSYNC=2 VKD3D_CONFIG=a;reboot PATH=/tmp %command%; rm -rf ~") == set()
    assert found("-dx11") == set()  # (Not said to be the game's)
    assert proton_options.parse(["PROTON_NO_FSYNC=1", "LD_PRELOAD=x", "-dx11", "-x; reboot", 3]) == (
        {"PROTON_NO_FSYNC": "1", "PROTON_NO_ESYNC": "1"}, ["-dx11"])
    assert proton_options.known("PULSE_LATENCY_MSEC=60\n") is None


def test_what_stands_out():
    reports = [_report(1, "PROTON_USE_WINED3D=1 %command%") for _ in range(6)] + [_report(1) for _ in range(20)]
    reports += [_report(1, "PROTON_USE_WINED3D=1 %command%", verdict="no") for _ in range(50)]        # Didn't work
    reports += [_report(1, "PROTON_NO_FSYNC=1 %command%", days=400) for _ in range(50)]               # Long ago
    reports += [_report(2, "PROTON_NO_ESYNC=1 %command%") for _ in range(4)]                          # Too few
    for app in range(10, 40):  # A matter of taste: as common everywhere
        reports += [_report(app, "PROTON_ENABLE_WAYLAND=1 %command%")] * 6 + [_report(app)] * 14
    out, *_ = ps.boil_down(reports)
    assert out == {"1": {card: {} and None or [{"options": ["PROTON_USE_WINED3D=1"], "players": 6, "of": 26}]
                         for card in ("", "amd")}}


def test_a_build_named_more_than_its_month_explains():
    reports = [_report(1, build="GE-Proton9-20", days=3)] * 6 + [_report(1, build="GE-Proton11-3-x86_64")] * 4
    reports += [_report(app, build="GE-Proton11-3") for app in range(100, 190)]
    reports += [_report(5, build="9.0-4")] * 8  # Valve's: comes with Steam alone
    assert ps.boil_down(reports)[0] == {
        "1": {"": [{"build": "GE-Proton9-20", "players": 6, "of": 10}]}}


def test_reports_are_read_piece_by_piece(tmp_path, monkeypatch):
    every = [{"n": n, "text": "é],[{\" " * 50} for n in range(9000)]
    data = json.dumps(every, ensure_ascii=False, indent=2).encode()
    assert len(data) > 3 << 20
    archive = tmp_path / "r.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("reports.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    assert list(ps.reports(archive)) == every


def test_newest_dump_and_the_file_made_once(tmp_path, monkeypatch):
    listing = [{"name": n, "download_url": f"https://x/{n}"} for n in
               ("reports_apr1_2019.tar.gz", "reports_nov1_2026.tar.gz", "reports_dec1_2025.tar.gz", "README.md")]
    monkeypatch.setattr(ps.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(listing).encode()))
    assert ps.newest_dump() == ("reports_nov1_2026.tar.gz", "https://x/reports_nov1_2026.tar.gz")
    fetched = []
    monkeypatch.setattr(ps.urllib.request, "urlretrieve", lambda url, to: fetched.append(url))
    monkeypatch.setattr(ps, "reports", lambda archive: [_report(7, "%command% -dx11", gpu="NVIDIA GeForce RTX 4080")] * 25
                        + [_report(app) for app in range(100, 300)])
    assert ps.update() and not ps.update() and len(fetched) == 1
    dx11 = ps.Suggestion(25, 25, None, ("-dx11",))
    assert ps.suggestions(7, "nvidia") == ps.suggestions(7, "amd") == [dx11]  # (No AMD report: everybody's)
    assert ps.suggestions(100, "amd") == ps.suggestions(None, "amd") == []
    paths.PLAYER_SUGGESTIONS.write_text("{")
    assert ps.suggestions(7, "nvidia") == []


def test_chosen_options_start_the_game_with_them():
    for name in ("GE-Proton11-12-x86_64", "GE-Proton11-19-x86_64"):
        (paths.PROTON_VERSIONS / name).mkdir(parents=True)
        (paths.PROTON_VERSIONS / name / "proton").touch()
    proton.choose("g", None, ("PROTON_NO_FSYNC=1", "LD_PRELOAD=/x.so"))  # (As if the file had been written by hand)
    choice = proton.choice("g")
    assert choice.options == ("PROTON_NO_FSYNC=1",) and choice.changed and choice.used == choice.newest
    proton.choose("g", "GE-Proton9-20")  # Not here: the newest meanwhile
    choice = proton.choice("g")
    assert choice.missing == "GE-Proton9-20" and choice.used == choice.newest and choice.options == ()
    (paths.PROTON_VERSIONS / "GE-Proton9-20").mkdir()
    (paths.PROTON_VERSIONS / "GE-Proton9-20/proton").touch()
    assert proton.choice("g").used == "GE-Proton9-20" and proton.choice("g").missing is None


def test_launch_command_and_launch_json(monkeypatch):
    from play.config import LaunchType
    monkeypatch.setattr("play.emulator.which_wrapper", lambda name: f"/bin/{name}")
    monkeypatch.setattr(LaunchConfig, "_find_proton_path", lambda self: "/p/proton")
    config = LaunchConfig(LaunchType.EXECUTABLE, executable_path="/g/a.exe", proton_prefix="/x", proton_version="P",
                          options=("PROTON_NO_FSYNC=1", "-dx11", "LD_PRELOAD=/x.so", "-x;reboot"))
    command = config.get_command("/g")
    assert "export PROTON_NO_FSYNC=1 PROTON_NO_ESYNC=1 && " in command and command.endswith("./a.exe -dx11")
    assert "LD_PRELOAD" not in command and "reboot" not in command
    assert "options" not in config.to_dict()


def test_a_game_that_is_not_from_steam_is_found_by_its_name(monkeypatch):
    class Game:
        def __init__(self, title, steam_app_id=None):
            self.title, self.steam_app_id = title, steam_app_id
    reports = [_report(app, "%command% -dx11") for app, count in ((7, 9), (8, 6)) for _ in range(count)]
    for report in reports:
        report["app"]["title"] = "Call of Duty®: Black Ops"
    games, fixes, names = ps.boil_down([*reports, *(_report(9) for _ in range(40))])
    assert names == {"callofdutyblackops": "7"}  # On Steam twice: the one with more reports
    monkeypatch.setattr(ps, "_read", lambda: {"games": games, "names": names})
    assert ps.app_id(Game("Call of Duty: Black Ops")) == 7 and ps.app_id(Game("Call of Duty: Black Ops", 5)) == 5
    assert ps.app_id(Game("Baldur's Gate III")) == 1086940 and ps.app_id(Game("Call of Duty")) is None


def test_every_other_name_is_one():
    assert all(name == ps._name(name) for name in ps.OTHER_NAMES)

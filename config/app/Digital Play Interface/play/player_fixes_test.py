"""Single players' fixes: what of a report is kept, what isn't, how they're put together."""

import pytest

from play import player_fixes as pf

DAY = 86400
NOW = 2000 * DAY


def _report(note="", options="", needed=False, days=0, build="", gpu="AMD Radeon RX 7900", **responses):
    said = {"verdict": "yes", "concludingNotes": note, "launchOptions": options, "customProtonVersion": build, **responses}
    if needed:
        said |= {"triedOob": "yes", "verdictOob": "no"}
    return {"timestamp": NOW - days * DAY, "systemInfo": {"gpu": gpu}, "responses": said}


def _best(*reports):
    return pf.best([f for f in map(pf.of_report, reports) if f], NOW)


DLL = "Needed to delete Plugins/SpeechWrapper.dll. Otherwise the game wouldn't launch."


@pytest.mark.parametrize("note", [
    DLL,
    "Game crashes on startup because of launcher, can be bypassed by removing `game_launcher.exe`.",
    "The game would just show a black screen. I had to change the config file settings.ini to use DirectX 12.",
])
def test_the_trouble_and_what_was_done_is_kept(note):
    assert _best(_report(f"Great game. {note} Runs at 60 fps."))[0]["text"].startswith(note[:40])


@pytest.mark.parametrize("note", [
    "Works perfectly out of the box, no tinkering needed at all.",
    "The game wouldn't launch, I had to switch to Proton Experimental.",        # The newest GE-Proton is used already
    "It wouldn't start on my Steam Deck until I changed the config.",
    "The game wouldn't launch until I set the launch options, had to add them.",  # Which?
    "The game wouldn't start so I had to run it and set the following:",
    "The game wouldn't launch from my NTFS drive, had to move and install it on ext4.",
])
def test_the_rest_is_not(note):
    assert not _best(_report(note))


def test_not_from_a_steam_deck_nor_old_nor_where_it_never_worked():
    assert _best(_report(DLL))
    assert not _best(_report(DLL, gpu="AMD Custom GPU 0405 (vangogh)"))
    assert not _best(_report(DLL, days=pf.DAYS + 1))
    assert not _best(_report(DLL, verdict="no"))


def test_an_option_the_game_did_not_run_without():
    assert not _best(_report(options="PROTON_USE_WINED3D=1 %command%"))  # Had it on, no more
    one, = _best(_report(options="PROTON_USE_WINED3D=1 %command%", needed=True), _report(options="PROTON_USE_WINED3D=1 %command%", needed=True, days=40))
    assert one["option"] == "PROTON_USE_WINED3D=1" and one["players"] == 2 and one["month"] == "1975-06" and one["text"] == ""
    assert not _best(_report(options="PROTON_ENABLE_WAYLAND=1 LD_PRELOAD=/x.so %command%", needed=True))
    assert not _best(_report(options="PROTON_NO_ESYNC=1 PROTON_NO_FSYNC=1 PROTON_USE_WOW64=1 %command%", needed=True))  # Which?


def test_a_text_stays_with_the_option_it_is_about():
    note = "The game would crash on launch, adding PROTON_NO_ESYNC=1 fixed it completely."
    found = {f["option"]: f["text"] for f in _best(_report(note, "PROTON_NO_ESYNC=1 %command% -dx11", needed=True))}
    assert found == {"PROTON_NO_ESYNC=1": note, "-dx11": ""}


def test_a_text_about_something_else_is_a_fix_of_its_own():
    found = _best(_report(DLL, "PROTON_USE_WINED3D=1 %command%", needed=True))
    assert {(f["option"], f["text"]) for f in found} == {("PROTON_USE_WINED3D=1", ""), (None, DLL)}


def test_an_older_build_only_if_newer_ones_do_not_do():
    works = "You need GE-Proton10-5, it doesn't work with any other version."
    assert _best(_report(works, build="GE-Proton10-5"))[0]["build"] == "GE-Proton10-5"
    assert not _best(_report("I had to use GE-Proton10-5 and it runs very well.", build="GE-Proton10-5"))


def test_shown_what_applies_here(monkeypatch):
    def entry(**given):
        return {"text": "", "option": None, "build": None, "card": "", "month": "2026-08", "players": 1, **given}
    monkeypatch.setattr("os.cpu_count", lambda: 8)
    entries = [entry(option="VKD3D_DISABLE_EXTENSIONS=VK_NV_x", card="nvidia"), entry(option="-dx11"), entry(build="GE-Proton11-19"),
               entry(option="LD_PRELOAD=x"), entry(option="WINE_CPU_TOPOLOGY=2:0,9"), entry(option="WINE_CPU_TOPOLOGY=2:0,7"), entry(text="t")]
    assert [f.option or f.text for f in pf.shown(entries, "amd", "GE-Proton11-19", {"-dx11"})] == ["WINE_CPU_TOPOLOGY=2:0,7", "t"]

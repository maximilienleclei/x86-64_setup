import os

from .retroarch import find_saves


def put(root, name):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'save')
    return path


def test_saves_only_with_exact_core_matching(tmp_path):
    for name in ('saves/Mesen/Zelda.srm', 'saves/Mesen/Zelda II.srm', 'saves/Snes9x/Zelda.srm',
                 'states/Mesen/Zelda.state'):  # No save states are kept any more
        put(tmp_path, name)
    files = find_saves('Mesen', {'zelda'}, tmp_path)
    assert [(f.path.relative_to(tmp_path).as_posix(), f.label) for f in files] == [('saves/Mesen/Zelda.srm', 'Save')]
    assert all(f.modified > 0 for f in files)


def test_mame_nvram_without_config_or_other_games(tmp_path):
    expected = put(tmp_path, 'saves/MAME/mame/nvram/dkong/ram')
    put(tmp_path, 'saves/MAME/mame/cfg/dkong.cfg')
    put(tmp_path, 'saves/MAME/mame/nvram/dkongjr/ram')
    assert [f.path for f in find_saves('MAME', {'dkong'}, tmp_path)] == [expected]


def test_no_saves_or_shared_card(tmp_path):
    put(tmp_path, 'saves/SwanStation/shared.mcr')
    assert find_saves('SwanStation', {'Tomb Raider'}, tmp_path) == []
    assert find_saves('Mesen', {'Missing'}, tmp_path) == []


def test_ps2_games_save_on_the_shared_cards(tmp_path):
    card = put(tmp_path, 'system/pcsx2/memcards/Mcd001.ps2')
    put(tmp_path, 'system/pcsx2/bios/scph39001.bin')
    found = find_saves('PCSX2', {'Okami'}, tmp_path)
    assert [(f.path, f.label) for f in found] == [(card, 'Memory card (every game)')]
    assert find_saves('SwanStation', {'Okami'}, tmp_path) == []


def test_core_folder_names(tmp_path):
    expected = put(tmp_path, 'saves/dolphin-emu/Animal Crossing.srm')
    assert [f.path for f in find_saves('Dolphin', {'Animal Crossing'}, tmp_path)] == [expected]
    expected = put(tmp_path, 'saves/ParaLLEl PS2/Okami.srm')
    assert [f.path for f in find_saves('PCSX2', {'Okami'}, tmp_path)] == [expected]


def test_windows_safe_colon_and_unicode_composition(tmp_path):
    expected = put(tmp_path, 'saves/melonDS DS/999∶ Pokémon.sav')
    assert [f.path for f in find_saves('melonDS DS', {'999: Poke\u0301mon'}, tmp_path)] == [expected]


def test_every_change_of_a_save_with_who_made_it(tmp_path):
    import json
    import time
    from save.retroarch import SaveFile, history, record, record_played
    saves = tmp_path / "saves" / "Mupen64Plus-Next"
    saves.mkdir(parents=True)
    zelda = saves / "Zelda.srm"
    zelda.write_bytes(b"legion's progress")
    record_played([SaveFile(zelda, time.time(), "Save")], time.time() - 60, "legion", tmp_path)
    zelda.write_bytes(b"the S10's progress")  # Brought by the desktop's Syncthing
    record([(zelda, "s10", "2030-01-02T10:00:00")], "android", tmp_path)
    record([(zelda, "s10", "2030-01-02T10:00:00")], "android", tmp_path)  # (Known: not again)
    assert [f.machine for f in history([SaveFile(zelda, 0, "Save")], tmp_path)] == ["s10", "legion"]
    zelda.write_bytes(b"changed while nothing watched")
    os.utime(zelda, (1, 1))
    found = history([SaveFile(zelda, 1, "Save")], tmp_path)
    assert [(f.machine, f.modified) for f in found][-1] == ("", 1)  # As it is now, by nobody
    assert len(json.loads((tmp_path / ".played/android.json").read_text())["saves/Mupen64Plus-Next/Zelda.srm"]) == 1


def test_a_record_from_before_histories_is_its_machines_one_change(tmp_path):
    import json
    from save.retroarch import SaveFile, history
    from save.proton_drive import sha1
    nvram = put(tmp_path, "saves/MAME/mame/nvram/mario/nvram")
    (tmp_path / ".played").mkdir()
    (tmp_path / ".played/legion.json").write_text(json.dumps(
        {"saves/MAME/mame/nvram/mario/nvram": {"sha1": sha1(nvram), "time": "2026-12-12T16:39:05"}}))
    assert [f.machine for f in history([SaveFile(nvram, 0, "Save (NVRAM)")], tmp_path)] == ["legion"]

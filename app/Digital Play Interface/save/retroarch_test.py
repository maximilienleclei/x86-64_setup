from .retroarch import find_saves


def put(root, name):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'save')
    return path


def test_files_slots_and_exact_core_matching(tmp_path):
    for name in ('saves/Mesen/Zelda.srm', 'states/Mesen/Zelda.state',
                 'states/Mesen/Zelda.state1', 'states/Mesen/Zelda.state.auto',
                 'states/Mesen/Zelda.state.auto.bak', 'states/Mesen/Zelda.state.png',
                 'saves/Mesen/Zelda II.srm', 'saves/bsnes/Zelda.srm'):
        put(tmp_path, name)
    files = find_saves('Mesen', {'zelda'}, tmp_path)
    assert {f.label for f in files} == {'Save', 'State 0', 'State 1', 'Auto state'}
    assert len(files) == 4
    assert all(f.modified > 0 for f in files)


def test_mame_nvram_without_config_or_other_games(tmp_path):
    expected = put(tmp_path, 'saves/MAME/mame/nvram/dkong/ram')
    put(tmp_path, 'saves/MAME/mame/cfg/dkong.cfg')
    put(tmp_path, 'saves/MAME/mame/nvram/dkongjr/ram')
    assert [f.path for f in find_saves('MAME', {'dkong'}, tmp_path)] == [expected]


def test_no_saves_or_shared_card(tmp_path):
    put(tmp_path, 'saves/Beetle PSX HW/shared.mcr')
    assert find_saves('Beetle PSX HW', {'Tomb Raider'}, tmp_path) == []
    assert find_saves('Mesen', {'Missing'}, tmp_path) == []


def test_ps2_games_save_on_the_shared_cards(tmp_path):
    card = put(tmp_path, 'system/pcsx2/memcards/Mcd001.ps2')
    put(tmp_path, 'system/pcsx2/bios/scph39001.bin')
    found = find_saves('PCSX2', {'Okami'}, tmp_path)
    assert [(f.path, f.label) for f in found] == [(card, 'Memory card (every game)')]
    assert find_saves('Beetle PSX HW', {'Okami'}, tmp_path) == []


def test_dolphin_core_folder_name(tmp_path):
    expected = put(tmp_path, 'states/dolphin-emu/Animal Crossing.state')
    assert [f.path for f in find_saves('Dolphin', {'Animal Crossing'}, tmp_path)] == [expected]


def test_windows_safe_colon_and_unicode_composition(tmp_path):
    expected = put(tmp_path, 'saves/melonDS/999∶ Pokémon.sav')
    assert [f.path for f in find_saves('melonDS', {'999: Poke\u0301mon'}, tmp_path)] == [expected]


def test_whose_files_by_their_content(tmp_path):
    import time
    from save.retroarch import SaveFile, record_played, who_wrote
    states = tmp_path / "states" / "Nintendo 64"
    states.mkdir(parents=True)
    state, save = states / "Zelda.state1", states / "Zelda.srm"
    state.write_bytes(b"legion's progress")
    save.write_bytes(b"old save")
    files = [SaveFile(state, state.stat().st_mtime, "State 1"), SaveFile(save, 0, "Save")]
    record_played(files, time.time() - 60, "legion", tmp_path)  # The state was written while playing
    found = {f.label: f for f in who_wrote(files, tmp_path)}
    assert found["State 1"].machine == "legion" and found["Save"].machine == ""
    state.write_bytes(b"desktop's progress")  # Changed elsewhere, not recorded: nobody's
    assert who_wrote([SaveFile(state, state.stat().st_mtime, "State 1")], tmp_path)[0].machine == ""

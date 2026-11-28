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
    assert {f.label for f in files} == {'Save', 'State 0', 'State 1', 'Auto state', 'Auto state (bak)'}
    assert len(files) == 5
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


def test_dolphin_core_folder_name(tmp_path):
    expected = put(tmp_path, 'states/dolphin-emu/Animal Crossing.state')
    assert [f.path for f in find_saves('Dolphin', {'Animal Crossing'}, tmp_path)] == [expected]


def test_windows_safe_colon_and_unicode_composition(tmp_path):
    expected = put(tmp_path, 'saves/melonDS/999∶ Pokémon.sav')
    assert [f.path for f in find_saves('melonDS', {'999: Poke\u0301mon'}, tmp_path)] == [expected]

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


def test_whose_files_by_their_content(tmp_path):
    import time
    from save.retroarch import SaveFile, record_played, who_wrote
    saves = tmp_path / "saves" / "Mupen64Plus-Next"
    saves.mkdir(parents=True)
    played, old = saves / "Zelda.srm", saves / "Mario.srm"
    played.write_bytes(b"legion's progress")
    old.write_bytes(b"old save")
    files = [SaveFile(played, played.stat().st_mtime, "Save"), SaveFile(old, 0, "Old save")]
    record_played(files, time.time() - 60, "legion", tmp_path)  # Zelda's was written while playing
    found = {f.label: f for f in who_wrote(files, tmp_path)}
    assert found["Save"].machine == "legion" and found["Old save"].machine == ""
    played.write_bytes(b"desktop's progress")  # Changed elsewhere, not recorded: nobody's
    assert who_wrote([SaveFile(played, played.stat().st_mtime, "Save")], tmp_path)[0].machine == ""

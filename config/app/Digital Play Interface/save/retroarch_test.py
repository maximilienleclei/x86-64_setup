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


def test_a_devices_burst_of_changes_is_one_session(tmp_path):
    import json
    from save.retroarch import record
    from save.proton_drive import sha1
    dq = put(tmp_path, "saves/Mesen/Dragon Quest.srm")
    (tmp_path / ".played").mkdir()
    older = [{"sha1": f"{i}", "time": f"2030-01-02T10:00:{i * 10:02}", "machine": "s9"} for i in range(5)]
    (tmp_path / ".played/android.json").write_text(json.dumps({"saves/Mesen/Dragon Quest.srm": older}))
    record([(dq, "s9", "2030-01-02T10:05:00")], "android", tmp_path, session_s=600)  # Same session
    dq.write_bytes(b"later")
    record([(dq, "s10", "2030-01-02T10:06:00")], "android", tmp_path, session_s=600)  # Another device
    dq.write_bytes(b"next day")
    record([(dq, "s10", "2030-01-03T09:00:00")], "android", tmp_path, session_s=600)  # Another session
    kept = json.loads((tmp_path / ".played/android.json").read_text())["saves/Mesen/Dragon Quest.srm"]
    assert [(c["machine"], c["time"]) for c in kept] == [
        ("s9", "2030-01-02T10:05:00"), ("s10", "2030-01-02T10:06:00"), ("s10", "2030-01-03T09:00:00")]
    assert kept[-1]["sha1"] == sha1(dq)


def test_a_record_from_before_histories_is_its_machines_one_change(tmp_path):
    import json
    from save.retroarch import SaveFile, history
    from save.proton_drive import sha1
    nvram = put(tmp_path, "saves/MAME/mame/nvram/mario/nvram")
    (tmp_path / ".played").mkdir()
    (tmp_path / ".played/legion.json").write_text(json.dumps(
        {"saves/MAME/mame/nvram/mario/nvram": {"sha1": sha1(nvram), "time": "2026-12-12T16:39:05"}}))
    assert [f.machine for f in history([SaveFile(nvram, 0, "Save (NVRAM)")], tmp_path)] == ["legion"]


def wua(path, folders):
    """A .wua as Cemu writes them: some data, its name table, the footer that locates it."""
    names = b"".join(bytes([len(n)]) + n.encode() for n in folders)
    data = b"\0" * 64
    sections = [0, len(data), len(data), 0, len(data), len(names)] + [0] * 6
    import struct
    footer = struct.pack(">12Q", *sections) + b"\0" * 32 + struct.pack(">QII", 0, 1, 0x169F52D6)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + names + footer)
    return path


def test_wii_u_saves_by_the_games_title(tmp_path):
    game = wua(tmp_path / "content/Mario Kart 8.wua", ["000500001010ec00_v1", "0005000e1010ec00_v64", "content"])
    own = put(tmp_path, "saves/Cemu/mlc01/usr/save/00050000/1010ec00/user/80000001/userdata.dat")
    shared = put(tmp_path, "saves/Cemu/mlc01/usr/save/00050000/1010ec00/user/common/rp0011.dat")
    put(tmp_path, "saves/Cemu/mlc01/usr/save/00050000/1010ec00/meta/meta.xml")  # Not a save
    put(tmp_path, "saves/Cemu/mlc01/usr/save/00050000/10143500/user/80000001/other.dat")  # Another game's
    found = find_saves("Cemu", {"Mario Kart 8"}, tmp_path, games=[game])
    assert sorted((f.path, f.label) for f in found) == sorted(
        [(own, "Save"), (shared, "Save (every account)")])
    assert find_saves("Cemu", {"Mario Kart 8"}, tmp_path) == []  # No file to read the title from


def test_wii_u_title_of_an_unpacked_game_or_an_unreadable_file(tmp_path):
    from .retroarch import wii_u_titles
    meta = tmp_path / "Game/meta/meta.xml"
    meta.parent.mkdir(parents=True)
    meta.write_text('<menu><title_id type="hexBinary" length="8">000500001010EC00</title_id></menu>')
    assert wii_u_titles(tmp_path / "Game") == {"1010ec00"}
    (tmp_path / "broken.wua").write_bytes(b"short")
    assert wii_u_titles(tmp_path / "broken.wua") == set()

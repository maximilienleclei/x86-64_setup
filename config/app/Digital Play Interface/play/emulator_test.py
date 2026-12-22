from pathlib import Path

import pytest

from play import emulator
from play.emulator import content_path, command, is_emulated, uses_setup


def test_systems():
    assert uses_setup("Windows") and not is_emulated("Windows")
    assert is_emulated("Mesen") and not uses_setup("Mesen")
    assert not uses_setup("Web Browser") and not is_emulated("Web Browser")
    assert not uses_setup("Sober") and not is_emulated("Sober")


def test_a_game_that_is_an_app_of_its_own(monkeypatch):
    monkeypatch.setattr(emulator.shutil, "which", lambda name: f"/usr/local/bin/{name}")
    assert emulator.native_app("Sober") == "/usr/local/bin/x86-64-setup-sober"
    assert emulator.native_app("Windows") is None
    monkeypatch.setattr(emulator.shutil, "which", lambda name: None)
    assert emulator.native_app("Sober") is None


def test_single_file_is_the_content(tmp_path):
    rom = tmp_path / "Dragon Quest.nes"
    rom.write_bytes(b"")
    assert content_path("Mesen", str(rom)) == str(rom)


def test_folder_prefers_cue_and_skips_tracks(tmp_path):
    game = tmp_path / "Rayman"
    game.mkdir()
    for name in ("Rayman (Track 01).bin", "Rayman (Track 02).bin", "Rayman.cue"):
        (game / name).write_bytes(b"")
    assert content_path("SwanStation", str(game)) == str(game / "Rayman.cue")


def test_multi_disc_gets_an_m3u(tmp_path):
    game = tmp_path / "Xenogears"
    game.mkdir()
    for name in ("Xenogears (Disc 2).cue", "Xenogears (Disc 1).cue",
                 "Xenogears (Disc 1).bin", "Xenogears (Disc 2).bin"):
        (game / name).write_bytes(b"")
    m3u = Path(content_path("SwanStation", str(game)))
    assert m3u == game / "Xenogears.m3u"
    assert m3u.read_text().splitlines() == ["Xenogears (Disc 1).cue", "Xenogears (Disc 2).cue"]


def test_a_mame_game_folder_starts_its_command_file(tmp_path):
    # A computer of MAME's with its software (a PDP-1 and a paper tape, an Apple IIe and a floppy): a folder whose
    # .cmd file gives MAME the machine and the media, beside the media and the machine's own ROMs
    game = tmp_path / "oregon"
    game.mkdir()
    for name in ("oregon.cmd", "OREGON1975APPLE.DSK", "apple2e.zip", "a2diskiing.zip"):
        (game / name).write_bytes(b"")
    assert content_path("MAME", str(game)) == str(game / "oregon.cmd")


def test_dreamcast_prefers_gdi(tmp_path):
    game = tmp_path / "Jet Grind Radio"
    game.mkdir()
    for name in ("Jet Grind Radio.cue", "Jet Grind Radio.gdi", "Jet Grind Radio (Track 1).bin"):
        (game / name).write_bytes(b"")
    assert content_path("Flycast", str(game)) == str(game / "Jet Grind Radio.gdi")


def test_switch_skips_updates(tmp_path):
    game = tmp_path / "Shiren"
    game.mkdir()
    (game / "Shiren [01002BF01D35E800][v1310720][US][Update].nsp").write_bytes(b"")
    (game / "Shiren [01002BF01D35E000][UNWN][v0].xci").write_bytes(b"")
    assert content_path("Eden", str(game)).endswith("[v0].xci")


def test_ps3_folder_loads_by_its_disc_file(tmp_path):
    sfb = tmp_path / "Demon's Souls" / "PS3_DISC.SFB"
    (sfb.parent / "PS3_GAME" / "USRDIR").mkdir(parents=True)
    sfb.write_bytes(b"")
    assert content_path("RPCS3", str(tmp_path / "Demon's Souls")) == str(sfb)


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """RetroArch, Eden and the Mesen, Cemu, RPCS3, xemu and Xenia Edge cores installed (wrappers on PATH)."""
    monkeypatch.setattr(emulator.shutil, "which",
                        lambda name: f"/usr/local/bin/{name}" if name.startswith("x86-64-setup-") else None)
    (tmp_path / "mesen_libretro.so").write_bytes(b"")
    for core in ("cemu", "rpcs3", "xemu", "xenia_edge"):
        (tmp_path / f"{core}_libretro.so").write_bytes(b"")
    monkeypatch.setattr(emulator, "LIBRETRO_DIR", tmp_path)


def test_retroarch_command(installed, tmp_path):
    rom = tmp_path / "Dragon Quest.nes"
    rom.write_bytes(b"")
    cmd, reason = command("Mesen", [("19830715 Family Computer", str(rom))])
    assert reason is None
    assert cmd == f"/usr/local/bin/x86-64-setup-retroarch -f -L {tmp_path}/mesen_libretro.so '{rom}'"


def test_wii_u_plays_in_retroarch(installed, tmp_path):
    cmd, _ = command("Cemu", [("20121118 Nintendo Wii U", str(tmp_path / "Mario Kart 8.wux"))])
    assert cmd == f"/usr/local/bin/x86-64-setup-retroarch -f -L {tmp_path}/cemu_libretro.so '{tmp_path}/Mario Kart 8.wux'"


def test_ps3_and_xbox_play_in_retroarch(installed, tmp_path):
    for system, platform, game, core in (
        ("RPCS3", "20061111 PlayStation 3", "God of War III.iso", "rpcs3"),
        ("xemu", "20011115 Xbox", "Ninja Gaiden.iso", "xemu"),
        ("Xenia", "20051122 Xbox 360", "Gears of War.iso", "xenia_edge"),
    ):
        cmd, reason = command(system, [(platform, str(tmp_path / game))])
        assert reason is None
        assert cmd == f"/usr/local/bin/x86-64-setup-retroarch -f -L {tmp_path}/{core}_libretro.so '{tmp_path}/{game}'"


def test_standalone_command(installed, tmp_path):
    cmd, _ = command("Eden", [("20170303 Nintendo Switch", str(tmp_path / "Metroid Dread.xci"))])
    assert cmd == f"/usr/local/bin/x86-64-setup-eden -f -g '{tmp_path}/Metroid Dread.xci'"


def test_wrappers_from_before_the_rename_still_found(monkeypatch):
    """A machine not rebuilt since arch_setup became x86-64_setup has arch-setup-* wrappers."""
    monkeypatch.setattr(emulator.shutil, "which",
                        lambda name: f"/usr/local/bin/{name}" if name.startswith("arch-setup-") else None)
    assert emulator.which_wrapper("x86-64-setup-umu") == "/usr/local/bin/arch-setup-umu"
    monkeypatch.setattr(emulator.shutil, "which", lambda name: f"/usr/local/bin/{name}")
    assert emulator.which_wrapper("x86-64-setup-umu") == "/usr/local/bin/x86-64-setup-umu"


def test_unavailable(installed):
    assert command("Snes9x", [("x", "/a.sfc")]) == (None, "The Snes9x RetroArch core is not installed")
    assert command("Xbox One", [("x", "/a.iso")]) == (None, "No emulator for Xbox One")


def test_standalone_emulators_saves_are_in_proton_drive():
    from paths import DIGITAL
    from play.emulator import saves_folders
    assert saves_folders("Eden") == [DIGITAL / "app/Eden"]
    assert saves_folders("RPCS3") == []  # RetroArch's core: in its system/rpcs3
    assert saves_folders("Cemu") == []  # RetroArch's: its own folder
    assert saves_folders("shadPS4") == [DIGITAL / "app/ShadPS4", DIGITAL / "app/SharpEmu"]  # Either plays them
    assert saves_folders("Mesen") == []  # RetroArch's: its own folder


def test_ps5_games_play_from_their_eboot_else_a_zar_else_a_pkg(tmp_path):
    from play.emulator import content_path
    game = tmp_path / "Astro Bot"
    game.mkdir()
    (game / "Astro Bot.pkg").write_text("")
    assert content_path("SharpEmu", str(game)) == str(game / "Astro Bot.pkg")
    (game / "Astro Bot.zar").write_text("")
    assert content_path("SharpEmu", str(game)) == str(game / "Astro Bot.zar")
    (game / "eboot.bin").write_text("")
    assert content_path("SharpEmu", str(game)) == str(game / "eboot.bin")


def test_switch_2_and_ps5_play_on_lichii_and_sharpemu():
    from play.emulator import STANDALONE, saves_folders
    assert STANDALONE["Lichii"].wrapper == "x86-64-setup-lichii"
    assert STANDALONE["SharpEmu"].wrapper == "x86-64-setup-sharpemu"
    assert [f.name for f in saves_folders("Lichii") + saves_folders("SharpEmu")] == ["Lichii", "SharpEmu"]


def test_ps4_games_play_on_shadps4_unless_only_a_pkg(tmp_path, monkeypatch):
    from play import emulator
    monkeypatch.setattr(emulator, "_which", lambda wrapper, binary: f"/usr/local/bin/{wrapper}")
    monkeypatch.setattr(emulator, "unavailable_reason", lambda system: None)
    unpacked, packed = tmp_path / "Bloodborne", tmp_path / "Gundam Breaker 3"
    unpacked.mkdir(); packed.mkdir()
    (unpacked / "eboot.bin").write_text("")
    (packed / "Gundam Breaker 3.pkg").write_text("")
    command, _ = emulator.command("shadPS4", [("PlayStation 4", str(unpacked))])
    assert command.startswith("/usr/local/bin/x86-64-setup-shadps4 -g ") and command.endswith("eboot.bin")
    command, _ = emulator.command("shadPS4", [("PlayStation 4", str(packed))])
    assert command.startswith("/usr/local/bin/x86-64-setup-sharpemu --window-mode=borderless ")
    assert command.endswith("Gundam Breaker 3.pkg'")

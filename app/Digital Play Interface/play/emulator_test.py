from pathlib import Path

import pytest

from play import emulator
from play.emulator import content_path, command, is_emulated, uses_setup


def test_systems():
    assert uses_setup("Windows") and not is_emulated("Windows")
    assert is_emulated("Mesen") and not uses_setup("Mesen")
    assert not uses_setup("Web Browser") and not is_emulated("Web Browser")


def test_single_file_is_the_content(tmp_path):
    rom = tmp_path / "Dragon Quest.nes"
    rom.write_bytes(b"")
    assert content_path("Mesen", str(rom)) == str(rom)


def test_folder_prefers_cue_and_skips_tracks(tmp_path):
    game = tmp_path / "Rayman"
    game.mkdir()
    for name in ("Rayman (Track 01).bin", "Rayman (Track 02).bin", "Rayman.cue"):
        (game / name).write_bytes(b"")
    assert content_path("Beetle PSX HW", str(game)) == str(game / "Rayman.cue")


def test_multi_disc_gets_an_m3u(tmp_path):
    game = tmp_path / "Xenogears"
    game.mkdir()
    for name in ("Xenogears (Disc 2).cue", "Xenogears (Disc 1).cue",
                 "Xenogears (Disc 1).bin", "Xenogears (Disc 2).bin"):
        (game / name).write_bytes(b"")
    m3u = Path(content_path("Beetle PSX HW", str(game)))
    assert m3u == game / "Xenogears.m3u"
    assert m3u.read_text().splitlines() == ["Xenogears (Disc 1).cue", "Xenogears (Disc 2).cue"]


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
    assert content_path("Ryujinx", str(game)).endswith("[v0].xci")


def test_ps3_folder_boots_eboot(tmp_path):
    eboot = tmp_path / "Demon's Souls" / "PS3_GAME" / "USRDIR" / "EBOOT.BIN"
    eboot.parent.mkdir(parents=True)
    eboot.write_bytes(b"")
    assert content_path("RPCS3", str(tmp_path / "Demon's Souls")) == str(eboot)


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """RetroArch, Cemu and the Mesen core installed (wrappers on PATH)."""
    monkeypatch.setattr(emulator.shutil, "which",
                        lambda name: f"/usr/local/bin/{name}" if name.startswith("x86-64-setup-") else None)
    (tmp_path / "mesen_libretro.so").write_bytes(b"")
    monkeypatch.setattr(emulator, "LIBRETRO_DIR", tmp_path)


def test_retroarch_command(installed, tmp_path):
    rom = tmp_path / "Dragon Quest.nes"
    rom.write_bytes(b"")
    cmd, reason = command("Mesen", [("19830715 Family Computer", str(rom))])
    assert reason is None
    assert cmd == f"/usr/local/bin/x86-64-setup-retroarch -f -L {tmp_path}/mesen_libretro.so '{rom}'"


def test_standalone_command(installed, tmp_path):
    cmd, _ = command("Cemu", [("20121118 Nintendo Wii U", str(tmp_path / "Mario Kart 8.wux"))])
    assert cmd == f"/usr/local/bin/x86-64-setup-cemu -f -g '{tmp_path}/Mario Kart 8.wux'"


def test_wrappers_from_before_the_rename_still_found(monkeypatch):
    """A machine not rebuilt since arch_setup became x86-64_setup has arch-setup-* wrappers."""
    monkeypatch.setattr(emulator.shutil, "which",
                        lambda name: f"/usr/local/bin/{name}" if name.startswith("arch-setup-") else None)
    assert emulator.which_wrapper("x86-64-setup-umu") == "/usr/local/bin/arch-setup-umu"
    monkeypatch.setattr(emulator.shutil, "which", lambda name: f"/usr/local/bin/{name}")
    assert emulator.which_wrapper("x86-64-setup-umu") == "/usr/local/bin/x86-64-setup-umu"


def test_unavailable(installed):
    assert command("bsnes", [("x", "/a.sfc")]) == (None, "The bsnes RetroArch core is not installed")
    assert command("Xenia", [("x", "/a.iso")]) == (None, "No emulator for Xenia")


def test_standalone_emulators_saves_are_in_proton_drive():
    from paths import DIGITAL
    from play.emulator import saves_folder
    assert saves_folder("Cemu") == DIGITAL / "app/Cemu"
    assert saves_folder("shadPS4") == saves_folder("ShadPS4") == DIGITAL / "app/ShadPS4"
    assert saves_folder("Mesen") is None  # RetroArch's: its own folder


def test_ps5_games_play_from_their_eboot_else_a_zar_else_a_pkg(tmp_path):
    from play.emulator import content_path
    game = tmp_path / "Astro Bot"
    game.mkdir()
    (game / "Astro Bot.pkg").write_text("")
    assert content_path("PS5", str(game)) == str(game / "Astro Bot.pkg")
    (game / "Astro Bot.zar").write_text("")
    assert content_path("PS5", str(game)) == str(game / "Astro Bot.zar")
    (game / "eboot.bin").write_text("")
    assert content_path("PS5", str(game)) == str(game / "eboot.bin")


def test_switch_2_and_ps5_play_on_lichii_and_sharpemu():
    from play.emulator import STANDALONE, saves_folder
    assert STANDALONE["Switch 2"].wrapper == "x86-64-setup-lichii"
    assert STANDALONE["PS5"].wrapper == "x86-64-setup-sharpemu"
    assert saves_folder("Switch 2").name == "Lichii" and saves_folder("PS5").name == "SharpEmu"

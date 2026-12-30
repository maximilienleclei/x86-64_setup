"""The newer upscaler a Windows game starts with (play/upscalers.py), from its own files."""

from pathlib import Path

from play import upscalers
from play.upscalers import DLSS, FSR4, OPTISCALER


def _game(folder: Path, *files: str) -> Path:
    for file in files:
        (folder / file).parent.mkdir(parents=True, exist_ok=True)
        (folder / file).write_bytes(b"")
    return folder


def test_each_machine_gets_its_cards_upgrade_where_the_game_has_what_it_replaces(tmp_path, monkeypatch):
    unreal = _game(tmp_path / "u", "Engine/Plugins/Runtime/Nvidia/DLSS/Binaries/ThirdParty/Win64/NVNGX_DLSS.dll",
                   "Game/Binaries/Win64/amd_fidelityfx_dx12.dll")
    dlss_only = _game(tmp_path / "d", "nvngx_dlss.dll", "libxess.dll")
    fsr4_sdk = _game(tmp_path / "f", "bin64/amd_fidelityfx_upscaler_dx12.dll", "bin64/nvngx_dlss.dll")
    vulkan = _game(tmp_path / "v", "amd_fidelityfx_vk.dll")
    plain = _game(tmp_path / "p", "game.exe")
    for online in (False, True):
        assert [upscalers.choose(g, online, upgrade=DLSS) for g in (unreal, dlss_only, fsr4_sdk, vulkan, plain)] \
            == [DLSS, DLSS, DLSS, None, None]  # (No OptiScaler on an NVIDIA card: DLSS is everywhere)
        assert [upscalers.choose(g, online, upgrade=FSR4) for g in (unreal, fsr4_sdk, plain)] == [FSR4, FSR4, None]
    # Without FSR 3.1: OptiScaler, FSR 4 behind what it has; offline only, and not for a game that refused it
    assert upscalers.choose(dlss_only, False, upgrade=FSR4) == OPTISCALER
    assert upscalers.choose(vulkan, False, upgrade=FSR4) == OPTISCALER
    assert upscalers.choose(dlss_only, True, upgrade=FSR4) is None
    assert upscalers.choose(dlss_only, False, optiscaler=False, upgrade=FSR4) is None
    # A machine without an upgrade (the Deck, the MacBook), or no folder at all
    assert upscalers.choose(None, False, upgrade=DLSS) is None
    monkeypatch.setattr("play.storage.this_host", lambda: "deck")
    assert upscalers.choose(unreal, False) is None


def test_this_machines_upgrade_is_x86_64_setups(monkeypatch):
    for host, upgrade in (("legion", DLSS), ("desktop", FSR4), ("deck", None), ("macbook", None)):
        monkeypatch.setattr("play.storage.this_host", lambda host=host: host)
        assert upscalers.this_upgrade() == upgrade


def test_what_proton_is_told_and_never_neural_rendering():
    assert upscalers.environment(DLSS) == {"PROTON_DLSS_UPGRADE": "1"}
    assert upscalers.environment(FSR4) == {"PROTON_FSR4_UPGRADE": "1"}
    assert upscalers.environment(None) == {}
    optiscaler = upscalers.environment(OPTISCALER)
    settings = dict(part.split("=") for part in optiscaler["PROTON_OPTISCALER_CONFIG"].split(";"))
    assert settings["Upscalers.Dx12Upscaler"] == "fsr31" and settings["FSR.UpscalerIndex"] == "0"
    assert settings["FrameGen.Enabled"] == "false"
    for upscaler in (DLSS, FSR4, OPTISCALER):
        told = " ".join(f"{k}={v}" for k, v in upscalers.environment(upscaler).items()).lower()
        assert "streamline" not in told and "dlssnr" not in told and "neural" not in told

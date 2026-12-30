"""The newest upscaler of this machine's graphics card in a Windows game, in place of the older one it ships: chosen
at each start from the files in the game's folder (no list of games), through GE-Proton.

Which upgrade a machine gets is x86-64_setup's config/hosts.py (UPSCALER_UPGRADES); its build fills Proton's cache
with the newest files for it (config/app/Proton/upscalers.py), so a game started offline gets them too.
  dlss  (legion) A game with DLSS (nvngx_dlss.dll): GE-Proton's newest DLSS (upscaler, ray reconstruction, frame
        generation) in its place, the driver told to load it (PROTON_DLSS_UPGRADE: NVIDIA's own DLSS override).
  fsr4  (desktop) A game with FSR 3.1 or later (amd_fidelityfx_dx12.dll, amd_fidelityfx_upscaler_dx12.dll): FSR 4
        behind it (PROTON_FSR4_UPGRADE: AMD's own FSR 4 upgrade). One without, but with another upscaler to take
        over (DLSS, XeSS, FSR 2 or FSR 3.1 Vulkan's file), and offline: OptiScaler, FSR 4 behind what the game
        calls (pick DLSS in its menu: OptiScaler shows it an NVIDIA card). OptiScaler hooks into the game, so never
        online (anti-cheat); a game that closed within a minute with it starts without it from then on
        (play/proton.py, record_run; the Proton button's choices bring it back).
A game with none of those files, an FSR built into its program, is left as it is. Nothing here ever adds NVIDIA's
neural rendering (DLSS 5's, Streamline's): no Streamline upgrade, and OptiScaler's settings are fixed (SETTINGS).

Looks at the game's folder: not on the UI thread (ui/interface/auto_config.py decides, LaunchConfig.upscaler
carries it to the command)."""

import logging
import os
from pathlib import Path

from play import devices, storage

log = logging.getLogger("play.upscalers")

DLSS = "dlss"
FSR4 = "fsr4"
OPTISCALER = "optiscaler"

# The files that tell which upscalers a game has (any folder of it; letter case ignored)
FILES = {
    "nvngx_dlss.dll": "dlss",
    "libxess.dll": "xess",
    "amd_fidelityfx_dx12.dll": "fsr3",           # FSR 3.1's (FidelityFX SDK 1.1)
    "amd_fidelityfx_upscaler_dx12.dll": "fsr3",  # FSR 3.1.5 and 4's (FidelityFX SDK 2)
    "amd_fidelityfx_vk.dll": "fsr3_vk",          # FSR 3.1 in Vulkan: FSR 4 only through OptiScaler
    "ffx_fsr2_api_x64.dll": "fsr2",
    "ffx_fsr2_api_dx12_x64.dll": "fsr2",
    "ffx_fsr2_api_vk_x64.dll": "fsr2",
}
TAKEN_OVER = {"dlss", "xess", "fsr2", "fsr3_vk"}  # What OptiScaler can run FSR 4 behind

# OptiScaler's settings (its OptiScaler.ini, written by GE-Proton from PROTON_OPTISCALER_CONFIG): FSR 4 behind every
# kind of game (DirectX 11 and Vulkan ones through DirectX 12, the only way FSR 4 runs), even on RDNA 3 (its own
# default there is FSR 3); its frame generation off; no splash on the screen at the start
SETTINGS = {
    "Upscalers.Dx12Upscaler": "fsr31",
    "Upscalers.Dx11Upscaler": "fsr31_12",
    "Upscalers.VulkanUpscaler": "fsr31_12",
    "FSR.UpscalerIndex": "0",
    "FrameGen.Enabled": "false",
    "Menu.DisableSplash": "true",
}


def this_upgrade() -> str | None:
    """This machine's (config/hosts.py UPSCALER_UPGRADES)."""
    return devices.setup_hosts().UPSCALER_UPGRADES.get(storage.this_host())


def found(folder: str | Path | None) -> frozenset[str]:
    """The upscalers whose files the game's folder has (FILES' values)."""
    kinds = set()
    if folder:
        for _, _, names in os.walk(folder):
            kinds.update(FILES[name.lower()] for name in names if name.lower() in FILES)
    return frozenset(kinds)


def choose(folder: str | Path | None, online: bool, optiscaler: bool = True, upgrade: str | None = None) -> str | None:
    """What the game starts with (DLSS, FSR4, OPTISCALER), or None. optiscaler: not refused by the game
    (play/proton.py); upgrade: this machine's (default: this_upgrade())."""
    upgrade = upgrade or this_upgrade()
    if upgrade not in (DLSS, FSR4):
        return None
    kinds = found(folder)
    if upgrade == DLSS:
        return DLSS if "dlss" in kinds else None
    if "fsr3" in kinds:
        return FSR4
    if not online and optiscaler and kinds & TAKEN_OVER:
        return OPTISCALER
    return None


def environment(upscaler: str | None) -> dict[str, str]:
    """The variables that tell GE-Proton (the newest files it has: "1")."""
    if upscaler == DLSS:
        return {"PROTON_DLSS_UPGRADE": "1"}
    if upscaler == FSR4:
        return {"PROTON_FSR4_UPGRADE": "1"}
    if upscaler == OPTISCALER:
        return {"PROTON_USE_OPTISCALER": "1", "PROTON_FSR4_UPGRADE": "1",
                "PROTON_OPTISCALER_CONFIG": ";".join(f"{name}={value}" for name, value in SETTINGS.items())}
    return {}

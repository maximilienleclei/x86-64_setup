"""A Windows game that ran out of graphics memory (VRAM) here: its next start saves some, one step more each time it
happens again, kept per game and machine in play/proton.py's file ("saving": the step, "saving_why": what was seen).

Seen after the game ends (trouble()), in the kernel's messages of the session (NVIDIA's driver says when an
allocation of graphics memory or its address space failed: the game rarely says more than "device lost" then) and in
what Proton printed (DXVK's and VKD3D-Proton's own out-of-memory errors, any make of card).

The steps, as far as they go (options(), all of them launch options of play/proton_options.py):
1. VKD3D_CONFIG=no_upload_hvv: DirectX 12's upload memory out of the card's (Resizable BAR) memory, into the
   system's. The NVIDIA driver handles a full card worst there (kakra/ogkm-experimental's measurements: a game
   failing after 1.5 min ran 24).
2. The game is told the card has BUDGETS[0] of its memory (DXGI, which DirectX 10 to 12 games ask how much there is:
   DXVK's dxgi.maxDeviceMemory): it keeps its textures smaller, and the desktop's own share fits beside it.
3. BUDGETS[1] of it.
Undone with the Proton button (play/proton.py choose(saving=0))."""

import logging
import re
import subprocess
from pathlib import Path

from play import crash_log

log = logging.getLogger("play.vram")

BUDGETS = 0.85, 0.70  # Steps 2 and 3: the share of the card's memory the game is told of
STEPS = 1 + len(BUDGETS)
UPLOAD = "VKD3D_CONFIG=no_upload_hvv"
BUDGET = "DXVK_CONFIG=dxgi.maxDeviceMemory="  # + MiB
SAID = 3  # Kernel lines kept in the game's log of it

# NVIDIA's kernel driver (NVRM) when graphics memory or its address space ran out; not the page size retries it
# recovers from by itself ("Sysmem alloc ... failed, retrying with page size")
_KERNEL = re.compile(r"NVRM: .*(\[NV_ERR_NO_MEMORY\]|ctxBufPoolReserve: Failed|can't update VA space"
                     r"|intermapRegisterDmaMapping: Failed to insert)")
_NVIDIA_TOTAL = ("nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits")
_DRM = Path("/sys/class/drm")


def options(step: int, mib: int | None) -> tuple[str, ...]:
    """The launch options of that step, on a card of mib MiB (None: unknown, no budget)."""
    out = [UPLOAD] if step >= 1 else []
    if step >= 2 and mib:
        out.append(f"{BUDGET}{int(mib * BUDGETS[min(step, STEPS) - 2])}")
    return tuple(out)


def describe(step: int) -> str:
    """For the player."""
    if step <= 1:
        return "DirectX 12's uploads kept out of graphics memory"
    return f"told the graphics card has {round(BUDGETS[min(step, STEPS) - 2] * 100)}% of its memory"


def merged(chosen: tuple[str, ...], saving: tuple[str, ...]) -> tuple[str, ...]:
    """The options the game plays with: one VKD3D_CONFIG of all the values of both (a variable has one value)."""
    out, vkd3d = [], []
    for option in (*chosen, *saving):
        name, _, value = option.partition("=")
        if name == "VKD3D_CONFIG":
            vkd3d += [v for v in value.split(",") if v not in vkd3d]
        elif option not in out:
            out.append(option)
    return (*out, *([f"VKD3D_CONFIG={','.join(sorted(vkd3d))}"] if vkd3d else []))


def kernel_lines(text: str) -> list[str]:
    """The kernel's lines of graphics memory trouble, each once."""
    return list(dict.fromkeys(line.strip() for line in text.splitlines() if _KERNEL.search(line)))


def _kernel_since(since: float, until: float) -> list[str]:
    """The session's (Unix times). Nothing if the journal can't be read."""
    try:
        done = subprocess.run(["journalctl", "--dmesg", "--quiet", "--no-pager", "--output=cat",
                               f"--since=@{int(since)}", f"--until=@{int(until) + 1}"],
                              capture_output=True, text=True, errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning(f"The kernel's messages can't be read ({e})")
        return []
    return kernel_lines(done.stdout)


def trouble(since: float, until: float, game_log: Path) -> str | None:
    """What says the game ran out of graphics memory between those times (Unix), if anything. Takes a while: never
    on the UI thread."""
    said = _kernel_since(since, until)
    if said:
        return f"The graphics driver ran out of memory ({len(said)} time{'s' * (len(said) > 1)}): {said[0]}"
    try:
        text = game_log.read_text(encoding="utf-8", errors="replace")[-crash_log.READ:]
    except OSError:
        return None
    return "Proton said the graphics card ran out of memory." if crash_log.out_of_memory(text) else None


def card_mib() -> int | None:
    """The graphics card's memory (MiB): the NVIDIA card's, else the largest AMD card's (an integrated one has
    little). Takes a moment: never on the UI thread."""
    try:
        done = subprocess.run(_NVIDIA_TOTAL, capture_output=True, text=True, timeout=10)
        mib = [int(line) for line in done.stdout.split() if line.isdigit()]
        if done.returncode == 0 and mib:
            return max(mib)
    except (OSError, subprocess.SubprocessError):
        pass
    sizes = []
    for total in _DRM.glob("card*/device/mem_info_vram_total"):
        try:
            sizes.append(int(total.read_text()) // 2**20)
        except (OSError, ValueError):
            continue
    return max(sizes, default=None)

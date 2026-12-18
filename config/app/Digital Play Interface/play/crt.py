"""CRT games (library/crt.tsv): a game drawn for a CRT plays inside gamescope, at the resolution it
draws at, scaled by whole pixels with no smoothing, and vkSlang (a Vulkan layer, x86-64_setup's
vkslang package) runs RetroArch's own CRT preset (paths.CRT_PRESET) over gamescope's output, so the
game looks as the emulated ones do. The preset is handed the game's own pixels (VKSLANG_SOURCE_RES
over exactly the area gamescope drew them in), so its scanlines follow the game's lines, and draws
them on a 4:3 screen, as a CRT showed every one of these modes. A game whose own window is larger than
that (a launcher, a start screen) gets a gamescope screen a whole multiple of it (crt.tsv Scale) and
runs fullscreen in it: the preset still gets the game's own pixels.

The layer runs in gamescope only (VKSLANG_PROCESS): a 32-bit game, an OpenGL one or a native port
gets it all the same. Without gamescope or the layer (a machine not rebuilt yet), games start as before.

Standard library only (no Qt).
"""

import csv
import logging
import shlex
import shutil
from functools import cache
from pathlib import Path

import paths
from library import registry

log = logging.getLogger("play.crt")

LAYER_MANIFEST = Path("/usr/share/vulkan/implicit_layer.d/vkslang.json")


@cache
def _sizes() -> dict[tuple[str, str], tuple[int, int, int]]:
    """crt.tsv: (Game, Date) -> (Width, Height, Scale)."""
    sizes = {}
    with open(paths.CRT_FILE, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            sizes[(row["Game"], row["Date"])] = (int(row["Width"]), int(row["Height"]), int(row["Scale"] or 1))
    return sizes


def resolution(normalized_title: str) -> tuple[int, int, int] | None:
    """The resolution a CRT game draws at and its gamescope screen's multiple of it, None for any
    other game."""
    sizes = _sizes()
    for game in registry.get_all_games():
        if game.normalized_title == normalized_title and (game.name, game.release_date) in sizes:
            return sizes[(game.name, game.release_date)]
    return None


def available() -> bool:
    """gamescope and the vkSlang layer are installed."""
    return shutil.which("gamescope") is not None and LAYER_MANIFEST.is_file()


def picture(size: tuple[int, int], screen: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where gamescope draws a game of that size on that screen: x, y, width, height (the largest
    whole multiple that fits, centred)."""
    (w, h), (sw, sh) = size, screen
    k = max(1, min(sw // w, sh // h))
    return (sw - w * k) // 2, (sh - h * k) // 2, w * k, h * k


def wrap(command: str, size: tuple[int, int], screen: tuple[int, int], scale: int = 1) -> str:
    """The game's shell command, run inside gamescope with the CRT preset over it.
    size: the game's resolution; screen: the screen's, in pixels; scale: gamescope's screen is
    that multiple of the game's resolution."""
    (w, h), (sw, sh) = size, screen
    x, y, pw, ph = picture((w * scale, h * scale), screen)
    env = {
        "ENABLE_VKSLANG": "1",
        "VKSLANG_PROCESS": "gamescope",
        "VKSLANG_PRESET": str(paths.CRT_PRESET),
        "VKSLANG_SOURCE_RES": f"{w}x{h}",
        "VKSLANG_SOURCE_FILTER": "nearest",
        "VKSLANG_SOURCE_RECT": f"{x},{y},{pw}x{ph}",
        "VKSLANG_DISPLAY_RECT": "4:3",
    }
    prefix = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    return (f"{prefix} gamescope --backend sdl -f -W {sw} -H {sh} -w {w * scale} -h {h * scale} -S integer -F nearest"
            f" -- /bin/sh -c {shlex.quote(command)}")


def command_for(normalized_title: str, command: str, screen: tuple[int, int] | None) -> str:
    """The command as it is, or wrapped for the CRT when the game is one and this machine can."""
    if screen is None:
        return command
    found = resolution(normalized_title)
    if found is None:
        return command
    if not available():
        log.info(f"'{normalized_title}' is a CRT game, but gamescope or vkSlang isn't installed: started as it is")
        return command
    width, height, scale = found
    return wrap(command, (width, height), screen, scale)

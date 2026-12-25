"""Games that stay smaller than the screen: played inside gamescope at their own size, scaled to fill it.

A Windows game's window is made full screen as it appears (x86-64_setup's KWin script,
config/system/Plasma/game_fullscreen/). One that keeps (or takes back) a size of its own is told to the interface
with that size, in pixels (ui/interface/game_window.py): it's remembered here, every machine sharing it
(paths.SCALED_GAMES), and the game started again inside gamescope at that size, scaled to the screen; from then on
it always starts so. As close to the game as drawn: whole pixels, no smoothing, when the screen is a whole multiple
of its size; else plainly stretched to fit (no sharpening, no upscaler of gamescope's: a game's own FSR is its own).

Standard library only (no Qt).
"""

import json
import logging
import shlex
import shutil

import paths

log = logging.getLogger("play.scaled")


def _load() -> dict[str, list[int]]:
    try:
        data = json.loads(paths.SCALED_GAMES.read_text())
    except (OSError, ValueError):
        return {}
    return {title: size for title, size in data.items()
            if isinstance(size, list) and len(size) == 2 and all(isinstance(n, int) and n > 0 for n in size)}


def size(normalized_title: str) -> tuple[int, int] | None:
    """The size a game draws at, if it's one that stays smaller than the screen."""
    found = _load().get(normalized_title)
    return (found[0], found[1]) if found else None


def remember(normalized_title: str, width: int, height: int):
    """A game that stayed this size (pixels): from now on played scaled."""
    data = _load()
    data[normalized_title] = [width, height]
    from save.backup import atomic_write  # (Atomically: synced by Proton Drive)
    atomic_write(paths.SCALED_GAMES, json.dumps(data, indent=1, sort_keys=True) + "\n")
    log.info(f"'{normalized_title}' stays {width}x{height}: played scaled from now on")


def wrap(command: str, game: tuple[int, int], screen: tuple[int, int]) -> str:
    """The game's shell command inside gamescope, the game at its size, gamescope filling the screen: whole pixels
    when the screen is a whole multiple of it, else stretched to fit, plainly."""
    (w, h), (sw, sh) = game, screen
    whole = sw % w == 0 and sh % h == 0 and sw // w == sh // h
    scaling = "-S integer -F nearest" if whole else "-S fit -F linear"
    return (f"gamescope --backend sdl -f -W {sw} -H {sh} -w {w} -h {h} {scaling}"
            f" -- /bin/sh -c {shlex.quote(command)}")


def command_for(normalized_title: str, command: str, screen: tuple[int, int] | None) -> str:
    """The command as it is, or inside gamescope for a game that stays smaller than the screen."""
    found = size(normalized_title)
    if found is None or screen is None:
        return command
    if shutil.which("gamescope") is None:
        log.info(f"'{normalized_title}' stays smaller than the screen, but gamescope isn't installed: started as it is")
        return command
    if found[0] >= screen[0] and found[1] >= screen[1]:
        return command  # (As large as this machine's screen: nothing to fill)
    return wrap(command, found, screen)

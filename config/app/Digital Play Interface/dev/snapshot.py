#!/usr/bin/env python3
"""Pictures of the interface in many states, to prove a change didn't alter how
anything looks: run it before and after, then compare the two folders.

    python dev/snapshot.py /tmp/before          # (on the old code)
    python dev/snapshot.py /tmp/after           # (on the new code)
    python dev/snapshot.py --compare /tmp/before /tmp/after

To snapshot another checkout (e.g. a worktree of the commit before your change),
run this same file from that checkout's folder (see harness.py).

Covers: a spread of games (installed or not, Windows / emulated / Web Browser,
with and without rankings, long names), controller focus walking through the
detail panel, the search box and filter, several window shapes. Everything that
animates is frozen (harness.start(still=True)).
"""

import sys
from pathlib import Path

import harness


def compare(a: Path, b: Path) -> int:
    from PyQt6.QtGui import QImage
    names_a = {p.name for p in a.glob("*.png")}
    names_b = {p.name for p in b.glob("*.png")}
    different = [f"only in {a}: {n}" for n in sorted(names_a - names_b)]
    different += [f"only in {b}: {n}" for n in sorted(names_b - names_a)]
    for name in sorted(names_a & names_b):
        if QImage(str(a / name)) != QImage(str(b / name)):
            different.append(f"differs: {name}")
    print("\n".join(different) or f"Identical ({len(names_a)} pictures)")
    return 1 if different else 0


def pick_games(window) -> list:
    """A few games of each kind (always the same ones for the same games.tsv)."""
    from play.emulator import is_emulated, is_web_game
    installed = window._installed_games
    kinds = {
        "windows_installed": lambda g: g.system == "Windows" and g.normalized_title in installed,
        "windows_missing": lambda g: g.system == "Windows" and g.normalized_title not in installed and not g.windows_only,
        "windows_only": lambda g: g.windows_only,
        "steam_installable": lambda g: g.steam_account and g.normalized_title not in installed,
        "emulated_installed": lambda g: is_emulated(g.system) and g.normalized_title in installed,
        "emulated_missing": lambda g: is_emulated(g.system) and g.normalized_title not in installed,
        "web": is_web_game,
        "no_rankings": lambda g: not g.rankings,
        "many_rankings": lambda g: len(g.rankings) >= 10,
        "series_middle": lambda g: g.previous is not None and g.next_titles,
        "long_name": lambda g: len(g.name) > 45,
    }
    games = sorted(window.games, key=lambda g: g.normalized_title)
    picked = {}
    for kind, test in kinds.items():
        for game in [g for g in games if test(g)][:2]:
            picked.setdefault(game.normalized_title, (kind, game))
    return list(picked.values())


def main(out: Path):
    from ui.input.gamepad import GamepadAction as A
    out.mkdir(parents=True, exist_ok=True)
    window, app = harness.start(still=True)
    nav = window.navigation
    count = 0

    def shoot(name: str):
        nonlocal count
        harness.settle(window, app)
        window.grab().save(str(out / f"{count:03d}_{name}.png"))
        count += 1

    def press(*actions):
        for action in actions:
            nav._on_action(action)
            nav._on_direction_released()
            nav._last_tap = None  # Each its own tap, however quick (no double taps: to the list's end...)

    games = pick_games(window)
    for kind, game in games:
        window._go_to_game(game)
        shoot(f"{kind}_page")
        # Walk the detail panel: main row, series row, storage panel, window buttons
        press(A.RIGHT)
        shoot(f"{kind}_detail")
        for i in range(4):
            press(A.DOWN)
            shoot(f"{kind}_down{i}")
        press(A.OPEN)  # A storage row's place opened (A there would Download / Delete)
        shoot(f"{kind}_select")
        press(A.RIGHT)
        shoot(f"{kind}_right")
        press(A.BACK, A.BACK, A.BACK)
        press(A.RIGHT, A.RIGHT, A.RIGHT, A.UP)
        shoot(f"{kind}_window_buttons")
        press(A.BACK)

    # Sidebar: zones, search, filters
    press(A.DOWN, A.DOWN)
    shoot("sidebar_down")
    window.sidebar.select_game(window.games[0])
    press(A.UP)
    shoot("sidebar_filter_zone")
    press(A.UP)
    shoot("sidebar_search_zone")
    press(A.DOWN, A.DOWN)
    for query in ("mario", "zzzz", ""):
        window.sidebar.search_box.setText(query)
        shoot(f"search_{query or 'cleared'}")
    for i in range(10):
        window._cycle_filter(1)
        shoot(f"filter_{i}")
    for i in range(10):
        window._cycle_filter(-1)

    # Window shapes
    for width, height in ((1920, 1080), (1400, 900), (800, 800), (640, 360), (2560, 1080)):
        window.resize(width, height)
        for kind, game in games[:4]:
            window._go_to_game(game)
            shoot(f"{width}x{height}_{kind}")

    print(f"{count} pictures in {out}")
    harness.finish(window)


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--compare":
        from PyQt6.QtGui import QGuiApplication
        _app = QGuiApplication([])
        sys.exit(compare(Path(args[1]), Path(args[2])))
    if len(args) != 1:
        sys.exit(__doc__)
    main(Path(args[0]))

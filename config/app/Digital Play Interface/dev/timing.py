#!/usr/bin/env python3
"""How long the things a user waits for take: startup, showing a game's page,
scrolling the list, searching, filtering, resizing.

    python dev/timing.py              # Timings
    python dev/timing.py --calls      # + where the time of showing a game goes (by cumulative time)
    python dev/timing.py --calls tottime   # ... by each function's own time

Everything here runs on the UI thread: while it runs, the interface is frozen.
Keep each at a few ms (a frame at 60 Hz is 16 ms; old hardware is several times
slower than a desktop). Run it before and after a change (to time another
checkout, run this same file from its folder: see harness.py).
"""

import cProfile
import pstats
import statistics
import sys
import time

START = time.perf_counter()
import harness  # noqa: E402


def main():
    window, app = harness.start()
    print(f"startup (shown, drives scanned)        {(time.perf_counter() - START) * 1000 - 200:8.0f} ms")
    sidebar, games = window.sidebar, window.sidebar.game_list
    nav = window.navigation

    def timed(label, action, runs=1):
        times = []
        for i in range(runs):
            start = time.perf_counter()
            action(i)
            app.processEvents()  # Painting included
            times.append((time.perf_counter() - start) * 1000)
        print(f"{label:38s} median {statistics.median(times):7.2f} ms   worst {max(times):7.2f} ms   ({runs} runs)")

    def show_game(i):
        item = games.item(i % games.count())
        games.setCurrentItem(item)
        games.scrollToItem(item)
        games.itemClicked.emit(item)

    def scroll_far(i):
        games.verticalScrollBar().setValue((i + 1) * 900)
        sidebar._emit_visible_games()

    def show_game_and_art(i):
        show_game(i + 200)
        while window.art_service.busy:
            harness.pump(app, 1)

    timed("show a game's page", show_game, 60)
    harness.settle(window, app)
    timed("  ... until its art is there too", show_game_and_art, 60)
    timed("show a game's page (seen before)", show_game, 60)
    timed("list: one step while holding Down", lambda i: nav._scroll_sidebar(1), 100)
    nav._on_direction_released()
    harness.pump(app, 50)
    timed("list: icons of a new screenful", scroll_far, 10)
    harness.pump(app, 300)
    timed("list: icons of a screenful seen before", scroll_far, 10)
    for query in ("a", "ma", "mar", "mario", ""):
        timed(f"search {query!r}", lambda i: sidebar.search_box.setText(query))
    timed("next / previous filter", lambda i: window.sidebar.cycle_filter(1 if i < 8 else -1), 16)
    timed("installed games changed", lambda i: window._set_installed_games(
        dict.fromkeys(window._installed_games, ["main"])), 5)
    timed("resize the window", lambda i: window.resize(1280 + 40 * (i % 5), 720 + 20 * (i % 5)), 10)

    if "--calls" in sys.argv:
        profiler = cProfile.Profile()
        profiler.enable()
        for i in range(60):
            show_game(i + 100)
            app.processEvents()
        profiler.disable()
        pstats.Stats(profiler).sort_stats(sys.argv[sys.argv.index("--calls") + 1] if sys.argv[-1] != "--calls" else "cumulative").print_stats(40)

    harness.finish(window)


if __name__ == "__main__":
    main()

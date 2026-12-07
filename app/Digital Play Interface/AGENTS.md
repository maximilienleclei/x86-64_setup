# Digital Play Interface

Part of x86-64_setup (`app/Digital Play Interface/`): its rules apply too (`../../AGENTS.md`; `python run_tests.py` at its root runs this folder's tests as well, and the repository is public). This folder runs straight from the checkout: no rebuild needed for a change here.

Commit your changes upon every new bugfix/feature.
Other agents may be working on the same branch as you, be careful not to mix git commands.
Use a separate Git worktree for each concurrent agent; never share this working directory.
Make sure to merge your changes into main at the end.

## Working on this codebase (read this first)

Run everything from this folder with the venv's Python: `/home/max/app/Digital Play Interface/venv/bin/python` (outside the repository, made by `run.sh`; worktrees use the same one). Personal data is in `data/` here, gitignored (the repository is public) and synced by Proton Drive: launch configs, art and its aliases, logo positions, API keys (`paths.py`, `INTERFACE_DATA`: the main checkout's, by absolute path), so a worktree sees them too.

**Before committing a change, run these three** (all offscreen: no window opens, no game is launched, no save or game folder is touched):

| What | Command | Expect |
|---|---|---|
| Tests | `QT_QPA_PLATFORM=offscreen python -m pytest -q` | all pass (a few seconds) |
| Looks | `python dev/snapshot.py /tmp/after`, then `python dev/snapshot.py --compare /tmp/before /tmp/after` | `Identical`, unless you meant to change how something looks (then look at the pictures that differ) |
| Speed | `python dev/timing.py` | nothing slower than before your change |

`/tmp/before` is the same snapshot command run on the code before your change: from a worktree of the previous commit, `cd` there and run `python /path/to/this/repo/dev/snapshot.py /tmp/before` (the dev tools run the code of the folder they're started from).

### Rules that keep the interface snappy and correct

1. **Never make the UI thread wait.** Everything in `ui/` runs on the UI thread unless it's inside a `BackgroundWorker.run()` or a `threading.Thread`. On the UI thread: no subprocess, no network, no decoding of big images, no walking of folders, nothing on a drive that may be asleep. Do those in a `BackgroundWorker` (`ui/interface/background.py`) and send the result back with a signal. `dev/timing.py` shows how long the UI thread is busy for each user action: keep each at a few ms (old hardware is several times slower).
2. **Images:** get a `QImageReader` only through `ui/interface/image.py` (`read_image()`, `open_reader()`): never `QImageReader(...)` directly, never from a `QBuffer`. Reading images from several threads otherwise deadlocks sooner or later (explained at the top of that file). `QPixmap` only on the UI thread; threads pass `QImage`.
3. **Styles:** to (re)apply a style sheet on an event (focus, hover, new game), use `theme.set_style(widget, style)`, not `widget.setStyleSheet(style)`: Qt redoes the widget's whole look on every `setStyleSheet`, even with the same text.
4. **Layout:** the whole interface is laid out at 1280x720 and drawn stretched to the window (`ui/widget/scaled_host.py`). Sizes in the code are for that 1280x720 layout. Nothing may scroll or need more room than that. Graphics effects (`QGraphics*Effect`) don't work inside it: paint instead (see `play_glow.py`).
5. **Identity of a game:** `Game.name` is what's shown (the games.tsv spelling). `Game.normalized_title` is the key for launch.json, art files, logo positions and the installed state. `Game.title` is the key for Proton prefixes. `Game.save_name` is the key for save backups (their folders in `Ludusavi`): the games.tsv name, plus ` (YEAR)` when two games share it. Don't mix them up.
6. **One place for each thing:** folders outside the repo: `paths.py`. Colours, button styles, ranking sources: `ui/theme.py`. Button icons: `ui/widget/icon.py`. Table look: `ui/widget/info_table.py`.
7. **`ui/window.py` only wires** widgets and services together. Logic goes in the widget (how it looks and is navigated), in `ui/interface/` (Qt services, threads) or in `play/`, `save/`, `library/`, `art/` (plain Python without Qt, unit-tested).
8. **Tests** live next to the code as `*_test.py`. Add some for new logic. Widget tests create the widget offscreen (`ui/widget/detail_nav_test.py` shows how).
9. **Scripts that drive the interface** (like `dev/snapshot.py`) must start it through `dev/harness.py`, which turns off Play (and the Setup dialog it may open), Change Art, storage jobs, saves and the network. Without it, pressing buttons from a script launches games, opens dialogs that block forever, or deletes game folders.

### Recipes

- **A new button on the detail page:** `ui/widget/detail.py`: create it with `_make_button()` in `_setup_layout` and add it to a row; add it to `_all_buttons()` and to its row in `_rows()` so the controller reaches it; give it a signal, connected in `ui/window.py` `_connect_signals`. Add a case to `ui/widget/detail_nav_test.py`.
- **A new table on the detail page:** subclass `InfoTable` (`ui/widget/info_table.py`; `rank_table.py` is the shortest example): fill the rows, then call `rows_changed()`.
- **A new ranking source:** scraper + output in `library/fetch/source/`, listed in `SCRAPERS` in `library/fetch/run.py`; its name and colour in `SOURCES` in `ui/theme.py` (the sidebar's dots and filter and the rank table follow from that); run `library/merge/run.py`.
- **A move and qBittorrent:** after a move, `play/qbittorrent.py` `record_move()` leaves a note in `~/app/qBittorrent/moves/`; this machine's own qBittorrent (each machine has its own torrents; x86-64_setup's `config/qbittorrent/follow_moves.py`) points the torrents at the new place when qBittorrent runs, so they keep seeding. Deleting a copy while others are left leaves the same note (`record_delete()`), to the first of those: a torrent that had the deleted copy takes it, one on another copy stays where it is.
- **A new drive:** `play/scan.py`: `ROOTS` and `STORAGES`; its colour in `ui/theme.py` `STORAGE_COLORS`.
- **A new emulated system:** `play/emulator.py` (`RETROARCH_CORES` or `STANDALONE`) and `play/scan.py` `SYSTEM_PLATFORMS` (games.tsv System -> platform folder names).
- **A new sidebar filter:** `ui/widget/sidebar.py`: `_FIXED_FILTERS`, `_filter_games()` (which games) and `_rebuild_list()` (their order).
- **A new kind of art:** `art/util.py` `_ART_CONFIG`, then `ui/interface/art.py`.
- **Something that takes time** (network, subprocess, big files): a `BackgroundWorker` subclass with a signal; keep a reference to it while it runs; `abandon()` it on quit. `ui/interface/art.py` is the model.
- **Something feels slow:** `python dev/timing.py --calls` lists where the time of showing a game's page goes (`--calls tottime`: by the functions' own time).

## Maintaining This Documentation

IMPORTANT! Update this file whenever:
- New files or directories are added/removed
- Directory structure changes
- Files are moved or renamed

---

## Codebase Tree

```
~/cloud/Proton Drive/consume/play/digital/games.tsv  # OUTSIDE the repo (absolute path so worktrees find it too): THE game list, loaded on startup: one game per row (Game = name shown in UI, System, Date, Source: "Steam (APPID, account)" = installable with steamcmd as that Steam account, "Windows Steam (APPID)" or "Battle.net" = doesn't run here: red, Play/Setup greyed out)
~/cloud/Proton Drive/consume/play/digital/steam-windows-not-installed-empty-follows.tsv  # OUTSIDE the repo, next to games.tsv
app/Digital Play Interface/
├── data/                                # Gitignored (personal; the repo is public), synced by Proton Drive, left off the install USB: launch.json (every launch config), incompatible.json (games that can't run on Linux, red in the sidebar), art/ (cached artwork), art_alias.json, logo_position.json (logo placement per game), exe_guess_skip_dirs.txt (more folders the exe guesser skips), online.json (the games played online), steamworks_files.txt (the file names of Steam's API in a game), hooks/ (optional personal hooks, play/hooks.py), steamgriddb_key
├── conftest.py                          # For every test: no personal hook (data/hooks/) runs, the online list is a temporary file, the Proton Drive daemon is never asked anything
├── log_files.py                         # Log files in ~/.local/state/digital_play_interface/logs (run from the menu, output goes nowhere otherwise): interface-YYYY-MM-DD.log (14 days kept), games/<normalized title>.log (all a game's command printed: hooks, install scripts, Proton, the game; last run)
├── log_files_test.py
├── paths.py                             # Every folder outside the repo (games.tsv, save backups, Steam, Proton: ~/app/Proton (version/ = Proton builds, prefix/ = one prefix per game), drives' mount point, cache, state: last played / last shown game, kept across reboots)
├── dev/                                 # Tools for working on the code (nothing the interface itself uses)
│   ├── harness.py                       # Starts the real interface offscreen with every side effect off (no play, no saves, no network, no Proton Drive daemon, no storage jobs)
│   ├── snapshot.py                      # Pictures of the interface in ~200 states, and --compare of two runs: proves a change didn't alter how anything looks
│   └── timing.py                        # How long the UI thread is busy for each user action (startup, showing a game, scrolling, searching...); --calls: where the time goes
├── art/                                 # (its data: art/, art_alias.json, logo_position.json in INTERFACE_DATA)
│   ├── util.py                          # Fetches and caches artwork from SteamGridDB (art types "hero" / "icon" / "logo": fetch_art, get_art_path; what it has nothing for isn't asked again until restart); search_url(); search aliases; logo positions
│   └── util_test.py
├── library/                             # Game loading (registry.py) and ranking aggregation (merge.json)
│   ├── fetch/
│   │   ├── source/                      # One scraper (.py) + output (.json) per ranking source
│   │   │                                # NOTE: gamalytic_revenue.json is FROZEN (Gamalytic paywalled revenue; scraper aborts)
│   │   │                                # SteamDB/Grouvee need a Cloudflare challenge solved by hand (window opens)
│   │   ├── run.py                       # Orchestrates all scrapers
│   │   └── utils.py
│   ├── merge/
│   │   ├── run.py                       # Combines scraped rankings into merge.json (ranks only, no game list)
│   │   ├── fix.json                     # Title aliases and corrections (also used to match games.tsv names to merge.json); "collections": collection -> member games, members get the collection's ranks
│   │   └── merge.json                   # Scraped ranks per game
│   ├── registry.py                      # Builds games from games.tsv, ranks looked up in merge.json (Game.name = games.tsv name, Game.title/normalized_title = merge.json identity for prefixes/launch config; Game.save_name = games.tsv name (+ year when shared) for save backups; dropped sources, curr_rank -1, stay in rankings but not in source_ids/source_count/best_rank)
│   └── registry_test.py
├── play/                                # Game launching and process management
│   ├── config.py                        # Launch config for Steam/Proton (umu, sandboxed)/custom ( every path in a command shell-quoted; launch.json written atomically); is_installed(), install_storages(), games_at() (the games a folder holds)
│   ├── config_test.py
│   ├── exe_guess.py                     # Which .exe starts a Windows game, guessed from its install folders (the first with one): Ludusavi's manifest Windows launch path (by Steam ID, else name; letter case ignored; also found deeper), else the likeliest .exe (installers, crash reporters, redistributables... left out; name closest to the game's); the manifest (~10 s to read) kept as a small index in the cache, rebuilt when it changes; folder walks: never on the UI thread
│   ├── exe_guess_test.py
│   ├── launch.py                        # A game's shell command (online or not per play/online.py, after the before_launch hook); starts it as a child process in its own session (the interface stays open), under `kde-inhibit --power` (KDE neither dims, blanks nor sleeps while it runs: a controller isn't activity for KDE's idle timer); its process ID goes in paths.RUNNING_GAME (the Sony TV's display profile lowers SDR brightness while that process lives); stop() = SIGTERM to its process group
│   ├── launch_test.py
│   ├── install_scripts.py               # What Steam does before a first launch, for Proton games: the game's install scripts (installscript.vdf, also in _CommonRedist/) in its prefix: registry entries, redistributables (VC++, DirectX, PhysX...) run silently in one session through the same sandbox; HasRunKey / OS requirements honoured as Steam does; done scripts remembered in the prefix (installscripts.json, by content). Run by the Proton command before the game (standard library only)
│   ├── install_scripts_test.py
│   ├── steam_session.py                 # The Steam client around a game that plays online through it: start (silently, waits until logged on; under a shell that outlives the script, as Steam's sandbox dies with its parent), stop (only if start opened it). Standard library only: runs in the game's command
│   ├── steam_session_test.py
│   ├── online.py                        # Online or offline, per game (the wifi button under Play): data/online.json lists the online ones, every other game is offline; through_steam(): an online game goes through the Steam client if it comes from Steam, uses Steam's API (one of the files listed in data/steamworks_files.txt) and Steam's store names no account of its own (asked once, cached), else online without Steam (Steam stays closed); can_go_online(): Windows games, but not Windows Steam / Battle.net ones nor those whose games.tsv Source is a 40-hex-digit ID (always offline)
│   ├── proton_sync.py                  # Games in the Proton Drive content folder: each game is left out of every machine (hidden, as a selective sync excludes a folder) until kept here; one brought back and kept (unhide + pin) is on this machine, by itself or through its platform folder; the rest is cloud-only (not on disk, listed from the client's index, which knows the games without what is in them) and not counted as installed; download() (unhide + pin, back when all its files are here; cancelled: left out again), unsync() (free + hide: off this machine, still in Proton Drive), download_to() (kept here meanwhile, then copied onto another drive: a plain copy there)
│   ├── proton_sync_test.py
│   ├── online_test.py
│   ├── hooks.py                         # Optional personal hooks in data/hooks/: before_launch <online|offline> <appid> <folder>... (in a Windows game's command, before it), after_install <appid> <folder> (after a steamcmd install); none needed, a failing one stops nothing
│   ├── hooks_test.py
│   ├── emulator.py                      # Emulated games (games.tsv System != Windows): RetroArch cores (RETROARCH_CORES) or standalone emulators (STANDALONE), via x86-64_setup's x86-64-setup-* wrappers; picks the file in a game folder (cue/m3u/gdi/EBOOT.BIN...; writes an .m3u for multi-disc RetroArch games); Web Browser games open in Brave (games.tsv Source URL)
│   ├── emulator_test.py
│   ├── monitor.py                       # Gamepad kill combo detection (L3+R3+L2+R2), active while a game runs
│   ├── scan.py                          # Install detection: lists game content folders on all drives (parallel, top-level only, cached in ~/.cache/digital_play_interface/installed.json); same-named games told apart via games.tsv System -> platform folder (SYSTEM_PLATFORMS); STORAGES: storage labels main (home content folder) / proton (Proton Drive content folder) / nvme / ssd480 / ssd240 / hdd / ehdd / sd, storage_of(path)
│   ├── mame_names.json                  # MAME romset (e.g. dkong.zip) -> game title, for scan.py
│   ├── scan_test.py
│   ├── storage.py                       # Game locations (a platform folder of each scan root: Windows, or the emulated game's platform via game_platform() (where its copies are, else the oldest platform folder of its System); this host's drives only (a ~/mnt mount point), unplugged ones (not mounted) greyed out); ROM files handled like folders, free space, steamcmd install (Windows build, cached login), copy (rsync, verified by size + file count) / move (copy, verify, delete original; rename on the same drive) / delete; copies and installs are written as hidden `.<game>.partial` (not scanned) and renamed once complete; relocate_configs() rewrites launch.json paths after a move
│   ├── storage_test.py
├── save/                                # Save backup/restore and cross-machine sync (Windows games only: emulated games' saves are in the emulators' own Proton Drive folders, untouched here)
│   ├── retroarch.py                      # Read-only per-ROM saves/states discovery in Proton Drive (retroarch_test.py); excludes thumbnails and shared memory cards
│   ├── ludusavi.py                      # Ludusavi CLI wrapper (games named as Ludusavi knows them: find_name(), by Steam ID, else games.tsv name / title with case and punctuation ignored); ludusavi_test.py
│   ├── proton_drive.py                 # Proton Drive's client (x86-64_setup's kosidhar-protondrive): sync status and account space (`protondrive`, its control socket), what Proton Drive holds, what's kept here and what's hidden (the daemon's own database, read only; its control socket), hide() / unhide() / pin() / free() (play/proton_sync.py; tested in proton_sync_test.py)
│   ├── backup.py                        # The newest backup wins: a game's folder in Proton Drive holds Ludusavi's backup, backup.json (its ID, machine, time) and per machine: machine_<host>.json (the backup its saves match), needs_backup_<host>.flag (played, not backed up yet: wins over the backup), status_history_<host>.json; a machine whose saves don't match restores the backup, once all its files are here (backup.json records how many files and bytes); folders from the old session tree are read as their newest session and converted on the next backup / restore
│   └── backup_test.py
├── ui/                                  # PyQt6 interface
│   ├── widget/                          # UI components
│   │   ├── dialog/                      # art_picker (frameless; d-pad/arrows: search row / tabs / art grid / Use Selected + Close; gets nav actions via handle_nav_action; each tab shows ~/Downloads' images first (newest 24, "Downloads" badge), then SteamGridDB's; using a Downloads one copies the file into art/data), launch_setting (Setup; frameless, window blurred behind it like art_picker); art_picker_nav_test.py
│   │   ├── sidebar.py                   # Game list (searchable, filterable; search box and filter are FIELD_WIDTH_SHARE of the width, leaving room for the logo); rows: rank dots, games.tsv release date, icon, install storage squares (one fixed slot per storage, stacked vertically, colors in theme.STORAGE_COLORS), name; fixed width fitted to the longest name, names capped at NAME_MAX_WIDTH (not resizable; longer names are elided, and the selected one scrolls horizontally in an endless loop, marquee-style, at the screen refresh rate with sub-pixel positions); scrollbar on the left (mirrors the hidden list scrollbar); row highlights fade out linearly from their middle
│   │   ├── game_row.py                  # GameItemDelegate: paints one row of the sidebar's game list (rank dots, date, icon, storage squares, name; the selected long name's marquee)
│   │   ├── download_label.py        # The Download button's label, painted over Play (a child covering it): the Proton Drive / Steam logo and "Download" on the left, the size on the right (8 characters, right-aligned, one decimal, two-letter unit: nothing moves when it arrives, its dot and unit always in the same columns); while the size is being asked, a ring spins centred on the space between the number and the unit
│   │   ├── icon.py                      # Button icons: Lucide SVGs (SVG_*) and svg_icon()
│   │   ├── detail.py                    # Game detail and launch panel (buttons and tables start at the hero's bottom, higher when a tall hero or a wide window would push them out of view (CONTENT_HEIGHT), so it never scrolls; Play / Change Art (no Setup button: its dialog opens on Play only when no exe is found) (Play: blue "Playing" while its game runs, other games' Play greyed out; "Download" (Steam's blue; no animated glow: focused = its hover colour) for a game that is nowhere here, its label painted over it by download_label.py: the logo of where it comes from and "Download" on the left, its size once known on the right (tooltip "Download from Proton Drive: 33.6 MB"); install_requested, to the storage panel's selected row (a Steam game: greyed out until one is)), with a small square wifi button (online, green / offline, red crossed out; play/online.py can_go_online(); on every other page too, greyed out and offline, never focused) and Previous Title/Next Title on a row below, and the storage panel (every game but Web Browser ones) under those, its bottom level with the tables'; Play and Change Art share the span of three buttons equally (Play: room for "Download 33.6 MB"), Previous/Next Title and the storage panel span it too; buttons, backup table and rank table (far right) in one row, equal gaps between them, tops level with Play (one layout, no narrow fallback; sized to fit a 1280px-wide window); series from games.tsv Follows); d-pad/arrows move between rows: window buttons / main / series ([wifi] Previous Title, Next Title), greyed-out or hidden buttons skipped; Down: Play -> wifi, Change Art -> Next Title (each else along that row), series row (or main row without series) -> storage panel; Up from its top row -> series row; B inside it backs out (buttons -> rows, stop picking a destination); Up: wifi/Previous Title -> Play, Next Title -> Change Art; Left from wifi -> game list; window buttons Down -> Change Art; the backup and rank tables are never focused nor lit (information only); a page's hero and logo arrive together (set_page_art), the previous game's staying up until then
│   │   ├── storage_panel.py             # Storage panel (detail page, under Previous/Next Title, bottom-aligned with the tables, every game with a platform folder; locations of the game's platform folder): table like the rank table but without a title row, one row per location (name, space bar in the storage's colour (no square), free space, this game's size there); one row of buttons for the selected row, always shown: Copy To... / Move To... (on a row without the game they act directly: copy from the fastest source (READ_SPEED_ORDER), move only when the game is in one place; on a row with it, then pick a destination row: A or Copy Here / Move Here) / Delete (press twice; on the Proton Drive row: Unsync, play/proton_sync.py); install_source() / install_size(): where Download gets the game and its size (Proton Drive: its mount; Steam: storage.fetch_steam_size(); asked once a session off the UI thread, only for the game shown; then actions_changed); a game in Proton Drive but not here, or a Steam Windows game, that is nowhere is installed by Play, which reads Download then (to the selected row: needs_install(), install_location(); actions_changed tells the window); the Proton Drive row shows the account's own space (fetched off the UI thread by `storage.fetch_proton_space()`; "?" until known); a running job (progress bar + Cancel Job), then for a few seconds its result, takes the buttons' place, so the panel never grows: all 8 locations + buttons fit under the series row at 1280x720 (20px rows, closer together in a shorter window, never scrolling)
│   │   ├── storage_panel_test.py
│   │   ├── detail_nav_test.py           # Controller navigation between the detail button rows
│   │   ├── play_glow.py                 # Animated Play button highlight (pulsing glow + sweeping sheen) while focused or hovered; the glow is a painted halo widget behind it (graphics effects break inside ScaledHost)
│   │   ├── hero.py                      # Large game artwork display; LogoLayer: draggable/scrollable logo over the hero, may reach 40% into the sidebar (LOGO_SIDEBAR_REACH) (window-wide backdrop; darkened behind the sidebar, fading out linearly from its middle to its right edge instead of a divider)
│   │   ├── info_table.py                # InfoTable: shared format of the rank, backup and storage tables (no title row, fixed width, never scrolls: short of room, rows get closer together (min 10px) and their text smaller); FILL tables (rank, backup) share all their height among their rows; HIGHLIGHT tables light up when focused or hovered (the storage table does not: only its selected and hovered rows do); subclasses fill their rows, then call rows_changed()
│   │   ├── rank_table.py                # Ranking table display (no title row; always shown, never focusable/highlighted, always reaching down to the bottom: its rows share the whole height (1 ranking: one row all the way down), no rankings: one blank row like that; all sources fit, rows closer together when there are many)
│   │   ├── ludusavi_status.py           # RetroArch games: live save/state files, modification dates, path tooltips (none: one blank row, as without a backup) (ludusavi_status_test.py); Windows backup table: save status history (latest 15), same format as the rank table (no title row): reaches the bottom, rows share the height, never scrolls, never focused nor lit (no backup: one blank row) (Proton Drive status = its border colour)
│   │   ├── sync_status.py            # Proton Drive sync status: SyncBorder, a rounded border around the backup table (green synced, pulsing blue syncing, yellow paused, red error, none when not running); tooltip on its header
│   │   ├── blur_overlay.py              # Blurred snapshot laid over the main window while the Change Art or Setup dialog is open
│   │   ├── scaled_host.py               # ScaledHost: the whole interface is always laid out at 1280x720 and drawn stretched to the window, across and down separately (QGraphicsView + proxy widget), so everything keeps its place relative to the window whatever its shape, and nothing scrolls; host_window() (real window from inside it), focus_widget() (focus inside it); scale_dialog(): dialogs (Change Art, Setup, save conflict) stretched the same way; scaled_host_test.py
│   │   ├── frame_pacer.py               # Fixed-rate repaint while fullscreen (prevents VRR brightness flicker)
│   │   └── window_controls.py           # Frameless window chrome: minimize/fullscreen/close buttons + edge resize (drag hero to move, double-click to maximize; dragging it while fullscreen leaves fullscreen and moves the window, as when maximized)
│   ├── interface/                       # Qt service layer (signals/slots): auto_config.py (AutoConfigJob: on Play, a Windows game's usable launch config, else one from its guessed exe, off the UI thread; IndexWarmup: Ludusavi's manifest indexed at startup; auto_config_test.py); retroarch.py (RetroarchSavesService: background save/state discovery, stale results ignored; retroarch_test.py); art.py (ArtService: a page's hero + logo decoded in background threads and announced together (page_art_loaded), recently seen pages kept in memory; icons a screenful per thread; missing art downloaded; art_test.py), play.py (GameRunner: one game at a time, polled for exit, kill combo; play_test.py), save.py (SavesService: one game's backup / restore in a thread, busy_job(); the backup table: date | ● what | machine for both kinds of game, a RetroArch file's machine from save/retroarch.py's .played/<host>.json records, written when its game ends; Play waits while Proton Drive transfers the shown game's saves folder (Ludusavi's or RetroArch's) or hasn't said its status yet: save/proton_drive.py StatusPoller's busy paths: Play greyed out meanwhile; nothing is restored at startup, a game's newer backup is restored when its page is shown and Proton Drive is done syncing; save_test.py); install_watch.py (InstallWatcher: inotify on every scan root + its platform folders (a scan of the Proton Drive content folder also asks Proton Drive which games aren't synced here: play/proton_sync.py), and /proc/self/mountinfo for drives plugged in/out; a change rescans just that root (debounced 500ms), so games copied/deleted by hand show up straight away; no polling; install_watch_test.py); storage.py (StorageService: one install/copy/move/delete job at a time in a daemon thread, rescans the drives after; install: not logged in to the game's account -> the login terminal, waited for, then the install; keeps running with the dialog closed, cancelled on quit after asking; its game's Play greyed out meanwhile); background.py (BackgroundWorker: abandonable daemon-thread fetches, never force-killed on quit); image.py (ALL image decoding goes through it: read_image / open_reader, safe from any thread; picks/downscales icon frames to the live screen scale)
│   ├── input/                           # gamepad.py (SDL2/evdev), navigation.py (focus state machine; controller ignored while a game runs; keyboard arrows/Enter/Escape = d-pad/A/B; sidebar zones search / filter / list; an open modal dialog with handle_nav_action() gets all actions), navigation_test.py
│   ├── asset/                           # Static images
│   ├── app.py                           # QApplication initialization
│   ├── window.py                        # MainWindow coordinator (its central widget: ScaledHost around the HeroBackdrop); only wires widgets and services together
│   └── theme.py                         # Stylesheet (font: Hack, as in Konsole; 11px), colours, button styles, ranking SOURCES (name + colour), set_style()
├── main.py
└── run.sh                               # Starts the interface (it stays open while games run); makes its venv in ~/app/Digital Play Interface/venv from requirements.txt when missing or outdated
```

---

## Launching

### Key Proton commands
- Online through Steam (play/online.py through_steam(), decided by ui/interface/auto_config.py on Play): steam_session.py start, then Proton itself (not umu, which empties STEAM_COMPAT_CLIENT_INSTALL_PATH) in x86-64-setup-proton-steam with the variables Steam would set (STEAM_COMPAT_*, SteamAppId), same prefix; steam_session.py stop after. Steam gets no library entry: it sees the game only while it runs
- Proton runs without the Steam client, through umu-launcher in x86-64_setup's sandbox (app/Proton.sh): `cd <exe folder> && PROTONPATH=<build> WINEPREFIX=<prefix> GAMEID=umu-APPID x86-64-setup-umu <game folder> ./game.exe` (`x86-64-setup-umu-online` when the game is online: play/online.py, the wifi button under Play)
- Before the game, the same command runs play/install_scripts.py: the install scripts not run yet in that prefix (a first launch, or after an update changed one), as Steam would; nothing new: a few file reads
- Everything Proton is in ~/app/Proton (the sandbox's home): version/ (Proton builds, e.g. GE-Proton), prefix/<Game.title>, umu's runtime (downloaded on its first, online, run)
- The sandbox sees only the game's folder (its scanned install folder, else steamapps/common/<game>, else the exe's folder; `game_folder_of()`), read-write

### Install detection
- Kept up to date live (ui/interface/install_watch.py): adding/removing/renaming a game folder by hand, or plugging a drive in/out, shows up within about a second
- A game is installed if a folder/ROM named after it is in a game content folder (see `ROOTS` in `play/scan.py`), or its Steam/executable launch config is installed
- A game's companions sit beside it in its platform folder and are never games: its extras in `zZzZz/<game>/` (`scan.EXTRAS`) and, for a one-file game, its update file `<game>.update.<ext>` ("Pikmin 4.update.nsp"); copy, move and delete take them along (`storage.companions`)
- Platform folders are named `YYYYMMDD Platform`; a drive root with an empty marker file `consume#play#digital#content#YYYYMMDD Platform` is a platform folder; one with marker `consume#play#digital#content` holds platform folders, as does `~/consume#play#digital#content` (games on the machine's own disk, Windows included; the interface makes a missing platform folder there when a game is copied or moved to it)
- Play is only enabled for installed games; Play on a Windows game without a usable launch config (none, or its exe gone) makes one in the background (ui/interface/auto_config.py): exe guessed by play/exe_guess.py, the newest Proton build in ~/app/Proton/version, prefix ~/app/Proton/prefix/<Game.title>; then plays it. Nothing found: Setup opens

### Emulated and Web Browser games (play/emulator.py)
- games.tsv System picks how a game runs: Windows -> launch config (Setup); Web Browser -> Brave tab (Source URL; `systemd-run --user brave URL`, a new tab if Brave runs); anything else -> emulator, no Setup (greyed out)
- RetroArch cores and standalone emulators (Cemu, Ryujinx, RPCS3, ShadPS4) are the ones x86-64_setup installs (config/emulator.toml); launched through its sandboxed `x86-64-setup-*` wrappers, which expose the ROM folders (Proton Drive content, SD_512GB, ~/consume#play#digital#content, the desktop HDD's play#digital#content) read-only
- Systems without an emulator (xemu, Xenia, Switch 2, PS5, ...) or with a missing core: Play greyed out

### Storage (play/storage.py, storage panel under Previous/Next Title)
- Download (Play's place): `steamcmd +@sSteamCmdForcePlatformType windows +force_install_dir '<location>/<games.tsv Game>' +login <account> +app_update <APPID> validate +quit` (steamcmd is in x86-64_setup's base packages); downloaded into `.<game>.partial`, renamed once complete; a cancelled install removes it, one that failed half-way keeps it (Download again resumes)
- A Steam game's size (on Download, before it's installed): steamcmd `+login anonymous +app_info_print APPID`, its Windows depots' public manifest sizes without other languages, low-violence versions or DLC (storage.steam_app_size(); kept a week in ~/.cache/digital_play_interface/steam_sizes.json); steamcmd runs take turns (storage.STEAMCMD_LOCK: install, login, size share its home)
- Each Steam game's account is in games.tsv: Source `Steam (APPID, account)` (from each account's `steamcmd +licenses_print`: account_a for the games only it owns, else account_b, which also gets the family-shared ones); steamcmd needs one interactive login per account, then uses its cached credentials (kept in its home, paths.STEAMCMD_HOME = ~/app/SteamCMD, which survives reboots; its default ~/.steam is on the system image, rebuilt at every boot): Download (Play's place) runs steamcmd and, when the account has none cached (NotLoggedIn), opens the login terminal (`konsole --separate`, steam_login() waits for it to close; Cancel Job closes it) and installs again
- Every game but Web Browser ones has the panel, listing every drive (its space); drives that can't hold the game's platform are greyed out and never a destination; Download (on Play) only for Steam Windows games
- Copy/move use rsync (into `.<game>.partial`, renamed once verified: a half-written copy never shows as installed); a move only deletes the original after the copy has the same size and file count
- A folder bundling several games ("DOOM, DOOM II, Final DOOM") is deleted as a whole: the confirmation says "Delete N Games"
- Games kept on this machine (play/proton_sync.py, protondrive unhide + pin / free + hide): a game (folder or ROM file) in Proton Drive that isn't kept on this machine shows Proton Drive's logo and its size on Download; when it's nowhere here, Play reads Download: to the selected row, copied straight from Proton Drive; nothing or the Proton Drive row (selectable then) selected: it's kept on this machine (Steam games too: Proton Drive first). On the Proton Drive row Delete is Unsync (released: off this machine only, still in Proton Drive and on the others; deleting it there would delete it everywhere)

### Launch config location
- All configs in one file: `paths.LAUNCH_CONFIGS` (`data/launch.json`, gitignored, next to the other personal data)

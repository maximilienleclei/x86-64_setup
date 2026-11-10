# video_game_interface

Commit your changes upon every new bugfix/feature.
Other agents may be working on the same branch as you, be careful not to mix git commands.
Use a separate Git worktree for each concurrent agent; never share this working directory.
Make sure to merge your changes into main at the end.

## Maintaining This Documentation

IMPORTANT! Update this file whenever:
- New files or directories are added/removed
- Directory structure changes
- Files are moved or renamed

---

## Codebase Tree

```
../games.tsv                             # OUTSIDE the repo (~/cloud/Dropbox/consume/play/digital/games.tsv, absolute path so worktrees find it too): THE game list, loaded on startup: one game per row (Game = name shown in UI, System, Date, Source: "Steam (APPID, account)" = installable with steamcmd as that Steam account, "Windows Steam (APPID)" = doesn't run here: red, Play/Setup greyed out)
../steam-windows-not-installed-empty-follows.tsv  # OUTSIDE the repo, next to games.tsv
video_game_interface/
├── art/
│   ├── data/                            # Cached artwork files (hashed filenames, gitignored)
│   ├── alias.json                       # Title aliases for art lookup
│   ├── logo_position.json               # User logo placement per game (drag/scroll on logo; fractions of hero)
│   └── util.py                          # Fetches and caches artwork from SteamGridDB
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
│   ├── registry.py                      # Builds games from games.tsv, ranks looked up in merge.json (Game.name = games.tsv name, Game.title/normalized_title = merge.json identity for saves/prefixes/launch config; dropped sources, curr_rank -1, stay in rankings but not in source_ids/source_count/best_rank)
│   └── registry_test.py
├── play/                                # Game launching and process management
│   ├── config.py                        # Launch config for Steam/Proton/custom (supports UMU_ID bypass); is_installed(), install_storages()
│   ├── launch.py                        # Starts a game's shell command as a child process in its own session (the interface stays open); stop() = SIGTERM to its process group
│   ├── emulator.py                      # Emulated games (games.tsv System != Windows): RetroArch cores (RETROARCH_CORES) or standalone emulators (STANDALONE), via arch_setup's arch-setup-* wrappers; picks the file in a game folder (cue/m3u/gdi/EBOOT.BIN...; writes an .m3u for multi-disc RetroArch games); Web Browser games open in Brave (games.tsv Source URL)
│   ├── emulator_test.py
│   ├── monitor.py                       # Gamepad kill combo detection (L3+R3+L2+R2), active while a game runs
│   ├── list_steam_games.py              # Lists installed Steam games
│   ├── scan.py                          # Install detection: lists game content folders on all drives (parallel, top-level only, cached in ~/.cache/video_game_interface/installed.json); same-named games told apart via games.tsv System -> platform folder (SYSTEM_PLATFORMS); STORAGES: storage labels main (home + Dropbox content folders) / nvme / ssd240 / ssd480 / hdd / ehdd / sd, storage_of(path)
│   ├── mame_names.json                  # MAME romset (e.g. dkong.zip) -> game title, for scan.py
│   ├── scan_test.py
│   ├── storage.py                       # Game locations (a platform folder of each scan root: Windows, or the emulated game's platform via game_platform() (where its copies are, else the oldest platform folder of its System); unplugged drives listed greyed out); ROM files handled like folders, free space, steamcmd install (Windows build, cached login), copy (rsync, verified by size + file count) / move (copy, verify, delete original; rename on the same drive) / delete; relocate_configs() rewrites launch.json paths after a move
│   ├── storage_test.py
│   ├── launch.json                      # All launch configs (single file)
│   └── incompatible.json                # Games that cannot run on Linux (shown red in sidebar)
├── save/                                # Save backup/restore and cross-machine sync
│   ├── ludusavi.py                      # Ludusavi CLI wrapper
│   ├── dropbox.py                       # Dropbox sync status (daemon command socket)
│   ├── dropbox_test.py
│   ├── session.py                       # Save conflict detection
│   └── session_test.py
├── ui/                                  # PyQt6 interface
│   ├── widget/                          # UI components
│   │   ├── dialog/                      # art_picker (frameless; d-pad/arrows: search row / tabs / art grid / Use Selected + Close; gets nav actions via handle_nav_action; each tab shows ~/Downloads' images first (newest 24, "Downloads" badge), then SteamGridDB's; using a Downloads one copies the file into art/data), sync_conflict, launch_setting (Setup; frameless, window blurred behind it like art_picker); art_picker_nav_test.py
│   │   ├── sidebar.py                   # Game list (searchable, filterable; search box and filter are FIELD_WIDTH_SHARE of the width, leaving room for the logo); rows: rank dots, games.tsv release date, icon, install storage squares (one fixed slot per storage, stacked vertically, colors in theme.STORAGE_COLORS), name; fixed width fitted to the longest name, names capped at NAME_MAX_WIDTH (not resizable; longer names are elided, and the selected one scrolls horizontally in an endless loop, marquee-style, at the screen refresh rate with sub-pixel positions); scrollbar on the left (mirrors the hidden list scrollbar); row highlights fade out linearly from their middle
│   │   ├── detail.py                    # Game detail and launch panel (buttons and tables start at the hero's bottom, higher when a tall hero or a wide window would push them out of view (CONTENT_HEIGHT), so it never scrolls; Play/Setup/Change Art (Play: blue "Playing" while its game runs, other games' Play greyed out), with Previous Title/Next Title on a row below, and the storage panel (every game but Web Browser ones) under those, its bottom level with the tables'; Play/Setup/Change Art equally wide, Previous/Next Title and the storage panel span them; buttons, backup table and rank table (far right) in one row, equal gaps between them, tops level with Play (one layout, no narrow fallback; sized to fit a 1280px-wide window); series from games.tsv Follows); d-pad/arrows move between rows: window buttons / main / series, greyed-out buttons skipped; Down: Play/Setup -> Previous Title, Change Art -> Next Title, series row (or main row without series) -> storage panel; Up from its top row -> series row; B inside it backs out (buttons -> rows, stop picking a destination); Up: Previous Title -> Play, Next Title -> Change Art; window buttons Down -> Change Art; the backup and rank tables are never focused nor lit (information only)
│   │   ├── storage_panel.py             # Storage panel (detail page, under Previous/Next Title, bottom-aligned with the tables, every game with a platform folder; locations of the game's platform folder): table like the rank table but without a title row, one row per location (name, space bar in the storage's colour (no square), free space, this game's size there); one row of buttons for the selected row, always shown: Copy To... / Move To... (then pick a destination row: A or Copy Here / Move Here) / Delete (press twice), or Install / Log In: <the game's account> while the game is nowhere; a running job (progress bar + Cancel Job), then for a few seconds its result, takes the buttons' place, so the panel never grows: all 8 locations + buttons fit under the series row at 1280x720 (20px rows, closer together in a shorter window, never scrolling)
│   │   ├── storage_panel_test.py
│   │   ├── detail_nav_test.py           # Controller navigation between the detail button rows
│   │   ├── play_glow.py                 # Animated Play button highlight (pulsing glow + sweeping sheen) while focused or hovered; the glow is a painted halo widget behind it (graphics effects break inside ScaledHost)
│   │   ├── hero.py                      # Large game artwork display; LogoLayer: draggable/scrollable logo over the hero, may reach 40% into the sidebar (LOGO_SIDEBAR_REACH) (window-wide backdrop; darkened behind the sidebar, fading out linearly from its middle to its right edge instead of a divider)
│   │   ├── info_table.py                # Shared format of the rank and backup tables (optional title row (TITLE_ROW; the rank, backup and storage tables have none), as tall as the buttons, top corners rounded like them; grow to content, scroll, lit like a focused button when focused or hovered); COMPRESS tables (rank, storage) never scroll: short of room, rows get closer together (min 10px) and their text smaller
│   │   ├── rank_table.py                # Ranking table display (no title row; always shown, never focusable/highlighted, always reaching down to the bottom: its rows share the whole height (1 ranking: one row all the way down), no rankings: one blank row like that; all sources fit, rows closer together when there are many)
│   │   ├── ludusavi_status.py           # Backup table: save status history (latest 15), same format as the rank table (no title row): reaches the bottom, rows share the height, never scrolls, never focused nor lit (no backup: one blank row) (Dropbox status = its border colour; a save conflict is resolved on Play)
│   │   ├── dropbox_status.py            # Dropbox sync status: DropboxBorder, a rounded border around the backup table (green synced, pulsing blue syncing, yellow paused, red error, none when not running); tooltip on its header
│   │   ├── blur_overlay.py              # Blurred snapshot laid over the main window while the Change Art or Setup dialog is open
│   │   ├── scaled_host.py               # ScaledHost: the whole interface is always laid out at 1280x720 and drawn stretched to the window, across and down separately (QGraphicsView + proxy widget), so everything keeps its place relative to the window whatever its shape, and nothing scrolls; host_window() (real window from inside it), focus_widget() (focus inside it); scale_dialog(): dialogs (Change Art, Setup, save conflict) stretched the same way; scaled_host_test.py
│   │   ├── frame_pacer.py               # Fixed-rate repaint while fullscreen (prevents VRR brightness flicker)
│   │   ├── window_controls.py           # Frameless window chrome: minimize/fullscreen/close buttons + edge resize (drag hero to move, double-click to maximize; dragging it while fullscreen leaves fullscreen and moves the window, as when maximized)
│   │   └── legend.py                    # Info legend (rankings explanation)
│   ├── interface/                       # Qt service layer (signals/slots): art.py, play.py (GameRunner: one game at a time, polled for exit, kill combo; play_test.py), save.py; install_watch.py (InstallWatcher: inotify on every scan root + its platform folders, and /proc/self/mountinfo for drives plugged in/out; a change rescans just that root (debounced 500ms), so games copied/deleted by hand show up straight away; no polling; install_watch_test.py); storage.py (StorageService: one install/copy/move/delete job at a time in a daemon thread, rescans the drives after; keeps running with the dialog closed, cancelled on quit after asking; its game's Play greyed out meanwhile); background.py (BackgroundWorker: abandonable daemon-thread fetches, never force-killed on quit); image.py (picks/downscales icon frames to the live screen scale)
│   ├── input/                           # gamepad.py (SDL2/evdev), navigation.py (focus state machine; controller ignored while a game runs; keyboard arrows/Enter/Escape = d-pad/A/B; sidebar zones search / filter / list; an open modal dialog with handle_nav_action() gets all actions), navigation_test.py
│   ├── asset/                           # Static images
│   ├── app.py                           # QApplication initialization
│   ├── window.py                        # MainWindow coordinator (its central widget: ScaledHost around the HeroBackdrop)
│   └── theme.py                         # Stylesheet (font: Hack, as in Konsole; 11px)
├── venv/                                # gitignored
├── main.py
└── run.sh                               # Starts the interface with its venv (it stays open while games run)
```

---

## Launching

### Key Proton commands
- Always use `waitforexitandrun` (not `run`) to trigger protonfixes
- Always pass `SteamAppId=APPID SteamGameId=APPID`
- In launch config: `"skip_steam_wrapper": true` adds `UMU_ID=umu-APPID` (skips Proton's steam.exe wrapper)

### Install detection
- Kept up to date live (ui/interface/install_watch.py): adding/removing/renaming a game folder by hand, or plugging a drive in/out, shows up within about a second
- A game is installed if a folder/ROM named after it is in a game content folder (see `ROOTS` in `play/scan.py`), or its Steam/executable launch config is installed
- Platform folders are named `YYYYMMDD Platform`; a drive root with an empty marker file `consume#play#digital#content#YYYYMMDD Platform` is a platform folder; one with marker `consume#play#digital#content` holds platform folders
- Play is only enabled for installed games; Play on an installed game without launch config opens Setup

### Emulated and Web Browser games (play/emulator.py)
- games.tsv System picks how a game runs: Windows -> launch config (Setup); Web Browser -> Brave tab (Source URL; `systemd-run --user brave URL`, a new tab if Brave runs); anything else -> emulator, no Setup (greyed out)
- RetroArch cores and standalone emulators (Cemu, Ryujinx, RPCS3, ShadPS4) are the ones arch_setup installs (config/emulator.toml); launched through its sandboxed `arch-setup-*` wrappers, which expose the ROM folders (Dropbox content, SD_512GB) read-only
- Systems without an emulator (xemu, Xenia, Switch 2, PS5, ...) or with a missing core: Play greyed out

### Storage (play/storage.py, storage panel under Previous/Next Title)
- Install: `steamcmd +@sSteamCmdForcePlatformType windows +force_install_dir '<location>/<games.tsv Game>' +login <account> +app_update <APPID> validate +quit` (steamcmd is in arch_setup's base packages); a cancelled/failed install removes the folder it created
- Each Steam game's account is in games.tsv: Source `Steam (APPID, account)` (from each account's `steamcmd +licenses_print`: account_a for the games only it owns, else account_b, which also gets the family-shared ones); steamcmd needs one interactive login per account (Log In: ... opens a terminal), then uses its cached credentials
- Every game but Web Browser ones has the panel, listing every drive (its space); drives that can't hold the game's platform are greyed out and never a destination; Install / Log In only for Steam Windows games
- Copy/move use rsync; a move only deletes the original after the copy has the same size and file count

### Launch config location
- All configs in `play/launch.json` (single file)

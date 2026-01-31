# Game Launcher - Architecture Guide

> **AI Agent Instruction**: When adding features to the launcher, always update this CLAUDE.md file to document new widgets, signals, and functionality.

## Overview

A Steam-like game library UI built with PyQt6 that displays games from the scraper database. Features a sidebar with game list (with source color dots and icons), source filter dropdown, and a detail panel showing hero banners and rankings. Desktop mode only (Big Picture mode planned for future).

## Quick Start

```bash
source ~/video_games_venv/bin/activate
cd /home/maximilienleclei/Nextcloud/repos/video_games
python -m launcher.main
```

## Architecture

```
launcher/
├── main.py                 # Entry point - creates QApplication + DesktopMainWindow
├── core/                   # Data layer (no Qt dependencies except cover_art.py)
│   ├── config.py           # Config + art directory paths (art/ in project folder)
│   ├── database.py         # LauncherDB - read-only access to games.db
│   ├── models.py           # Game, Ranking, Source dataclasses
│   ├── sources.py          # Source registry (colors, names for 14 sources)
│   ├── cover_art.py        # CoverArtManager - lazy loading for heroes, icons, logos
│   ├── game_links.py       # GameLinksManager - per-game links storage
│   ├── ludusavi.py         # LudusaviManager - save game backup/restore via Ludusavi
│   └── save_sessions.py    # SessionManager - cross-machine sync conflict detection
└── ui/                     # Presentation layer (PyQt6)
    ├── themes.py           # Steam dark theme constants + stylesheet
    ├── widgets/
    │   ├── game_detail.py  # GameDetail (hero with logo overlay, blurred section, rankings)
    │   ├── sidebar.py      # Sidebar (search, source filter, game list with dots/icons)
    │   ├── cover_picker.py # CoverPickerDialog (tabbed: heroes + icons)
    │   ├── links_dialog.py # LinksDialog - manage game links (wikis, guides, etc.)
    │   ├── ludusavi_progress_dialog.py  # Progress dialog for backup/restore
    │   ├── ludusavi_settings_dialog.py  # Ludusavi settings configuration
    │   └── save_conflict_dialog.py      # Save conflict resolution dialog
    └── desktop/
        └── main_window.py  # DesktopMainWindow (sidebar + detail + menu bar)
```

## Key Classes

### Core

| Class | File | Purpose |
|-------|------|---------|
| `Game` | models.py | Game with rankings, has `source_count`, `best_rank`, `source_ids` properties |
| `Ranking` | models.py | Single ranking entry (source_id, rank, rating, plays, etc.) |
| `Source` | models.py | Source metadata (id, name, color) |
| `LauncherDB` | database.py | Read-only DB access, `get_all_games()`, `search_games(query)` |
| `Config` | config.py | Persisted settings including `steamgriddb_api_key` and Ludusavi settings |
| `CoverArtManager` | cover_art.py | Lazy loading for heroes, icons, and logos with LRU cache |
| `GameLinksManager` | game_links.py | Per-game links storage and persistence |
| `LudusaviManager` | ludusavi.py | Save game backup/restore via Ludusavi CLI |
| `SessionManager` | save_sessions.py | Cross-machine sync conflict detection |

### UI Widgets

| Widget | File | Signals |
|--------|------|---------|
| `Sidebar` | sidebar.py | `game_selected(Game)`, `visible_games_changed(list)` |
| `GameDetail` | game_detail.py | `change_cover_requested(Game)`, `links_requested(Game)`, `backup_requested(Game)`, `restore_requested(Game)` |
| `CoverPickerDialog` | cover_picker.py | `hero_selected(QPixmap)`, `icon_selected(QPixmap)` |
| `LinksDialog` | links_dialog.py | `links_changed()` |
| `LudusaviProgressDialog` | ludusavi_progress_dialog.py | `operation_finished(OperationResult)` |
| `LudusaviSettingsDialog` | ludusavi_settings_dialog.py | `settings_changed()`, `backup_all_requested()`, `restore_all_requested()` |
| `SaveConflictDialog` | save_conflict_dialog.py | `conflict_resolved(str, str)` |
| `DesktopMainWindow` | main_window.py | Orchestrates sidebar + detail, handles art picker + links + Ludusavi |

## Sidebar Features

- **Search box**: Filters games by normalized title
- **Source filter dropdown**: Filter and sort by a specific source's rankings
- **Game list**: Shows source color dots (4x4 grid) + icon + title
- **Lazy icon loading**: Only loads icons for visible items (debounced on scroll)

### Source Color Dots

Each game row shows a 4x4 grid of dots (14 sources) indicating which rankings the game appears in. Dot colors are defined in `core/sources.py`.

## Data Flow

1. **Startup**: `DesktopMainWindow.__init__()` loads games from `LauncherDB` (instant, no art loading)
2. **Startup restore**: If enabled, `run_startup_restore()` syncs saves from Nextcloud before showing window
3. **Display**: Games sorted by source_count (desc), shown in Sidebar
4. **Visible icons**: `visible_games_changed` signal triggers lazy loading of visible icons
5. **Selection**: Click in sidebar → loads hero + logo on-demand → updates detail panel with blurred background
6. **Source filter**: Dropdown filters to games in that source, sorted by rank
7. **Game exit**: If auto-backup enabled, saves are automatically backed up when game closes

## Art Assets (SteamGridDB)

Three types of art from SteamGridDB:

| Type | Location | Usage |
|------|----------|-------|
| Heroes | `art/covers/{hash}.jpg` | Wide banners in detail panel (480px total height) |
| Logos | `art/logos/{hash}.png` | Game logos overlaid on hero clear section |
| Icons | `art/icons/{hash}.png` | Small icons in sidebar list (24px) |

### Detail Panel Hero Layout

The hero section in the detail panel has two parts:
- **Clear section** (280px): Shows the hero image with logo overlay
- **Blurred section** (200px): Shows blurred hero with darkening gradient, content (button, rankings) overlays this section with transparency

### Lazy Loading Strategy

**Heroes:**
- Loaded on-demand when a game is selected
- Only 1 hero in memory at a time
- Previous hero evicted when switching games
- Blurred version generated at load time

**Logos:**
- Loaded on-demand when a game is selected
- Only 1 logo in memory at a time
- Previous logo evicted when switching games
- Positioned in lower part of hero clear section

**Icons:**
- Loaded on-demand for visible list items
- LRU cache with max 50 icons
- Old icons evicted when cache is full
- Loading debounced (150ms after scroll stops)

**Fetching:**
- If art file doesn't exist on disk, fetches from SteamGridDB
- Requires `steamgriddb_api_key` in config

To enable SteamGridDB:
```python
from launcher.core.config import Config
Config().steamgriddb_api_key = "your_key"
```

### Art Picker

- Click "Change Art" button in detail panel
- Tabbed interface: **Heroes (Banners)** and **Icons**
- Each tab fetches up to 20 options from SteamGridDB
- Select and confirm each type independently
- New art replaces old file on disk

## Theme System

Colors defined in `ui/themes.py`:
- `STEAM_DARK_BG = "#1b2838"` - main background
- `STEAM_DARK_BG_LIGHT = "#2a475e"` - panels, hover states
- `STEAM_TEXT = "#c7d5e0"` - primary text
- `STEAM_ACCENT = "#66c0f4"` - focus highlights

`get_dark_stylesheet()` returns complete QSS for the app.

## Source Colors

Defined in `core/sources.py`. Each of the 14 scrapers has a unique color:
- Backloggd: coral/red tones
- Gamalytic: teal
- Grouvee: purple
- HLTB: blue tones
- SteamDB: orange tones
- Steam250: green
- Wikipedia: red

Use `get_source_color(source_id)` or `get_source_name(source_id)`.

## Database Schema (Read-Only)

The launcher reads from `../games.db` (parent directory). Schema:

```sql
games (id, title, normalized_title)
rankings (game_id, source, rank, rating, plays, copies_sold, revenue, is_current)
```

Only `is_current=1` rankings are loaded. The launcher never writes to the database.

## Logging

Logging is configured in `main.py` with timestamps. Key loggers:
- `launcher.main` - app startup
- `launcher.main_window` - window init, game loading
- `launcher.database` - DB queries
- `launcher.sidebar` - game list, filtering
- `launcher.cover_art` - art loading/fetching

## Extending the Launcher

### Adding a New Widget
1. Create widget in `ui/widgets/`
2. Add to `DesktopMainWindow._setup_ui()`
3. Connect signals in `_connect_signals()`
4. **Update this CLAUDE.md** with new widget and signals

### Adding a New Source
1. Add entry to `SOURCES` dict in `core/sources.py`
2. Colors should be visually distinct from existing sources

### Adding Settings
1. Add property to `Config` class in `core/config.py`
2. Properties auto-save via setter

## Controller Support

The launcher supports gamepad navigation using SDL2 and a kill-combo monitor using evdev.

### Architecture

```
core/
├── gamepad.py      # SDL2-based controller input for UI navigation
├── game_monitor.py # evdev-based background monitor for kill combo
├── navigation.py   # Focus management and navigation signals
└── process.py      # Game process launching and management
```

### Controller Navigation

| Input | Action |
|-------|--------|
| D-pad / Left stick | Navigate game list (hold for fast scroll) |
| A / Cross | Select / Confirm |
| B / Circle | Back |
| Start | Launch game (or open Setup if not configured) |
| LB / L1 | Previous source filter |
| RB / R1 | Next source filter |

### Kill Combo (L3 + R3 + L2 + R2)

While a game is running, press and hold **L3 + R3 + L2 + R2** simultaneously to:
1. Kill the running game process
2. Return to the launcher

This works even when the game has focus because evdev reads input in the background.

### Dependencies

```bash
# Desktop (includes bundled SDL2)
pip install pysdl2 pysdl2-dll evdev

# Steam Deck (use system SDL2)
sudo pacman -S sdl2
pip install pysdl2 evdev
```

### Key Classes

| Class | File | Purpose |
|-------|------|---------|
| `GamepadManager` | gamepad.py | SDL2 controller reader, emits `GamepadAction` signals |
| `GameMonitor` | game_monitor.py | evdev background monitor for kill combo |
| `NavigationManager` | navigation.py | Focus management, connects gamepad to UI |
| `ProcessManager` | process.py | Game launching/killing, integrates kill combo |

### Signals

| Class | Signal | Description |
|-------|--------|-------------|
| `NavigationManager` | `select_pressed()` | A/Cross button pressed |
| `NavigationManager` | `back_pressed()` | B/Circle button pressed |
| `NavigationManager` | `start_pressed()` | Start button pressed |
| `NavigationManager` | `focus_changed(FocusPanel)` | Focus moved between panels |
| `ProcessManager` | `game_started(str)` | Game launched (title) |
| `ProcessManager` | `game_stopped(str)` | Game exited (title) |
| `ProcessManager` | `ready_to_show()` | Kill combo triggered |

## Game Launching

Games can be configured for launching via the Setup dialog. Until configured, games show a grey "Setup" button; once configured, they show a green "Play" button.

### Launch Types

| Type | Description |
|------|-------------|
| Steam | Launch via Steam App ID (e.g., `steam steam://rungameid/730`) |
| Flatpak | Launch Flatpak app (e.g., `flatpak run com.example.Game`) |
| Executable | Run native Linux or Windows (via Proton) executable |
| Custom | Run any shell command |

### Per-Game Configuration

Configs stored in `~/.config/video_games_launcher/game_configs.json`:

```json
{
  "counter-strike 2": {
    "launch_type": "steam",
    "steam_app_id": 730
  },
  "some windows game": {
    "launch_type": "executable",
    "executable_path": "/path/to/game.exe",
    "proton_prefix": "/home/user/.steam/steam/steamapps/compatdata/12345",
    "proton_version": "GE-Proton8-25"
  }
}
```

### Key Classes

| Class | File | Purpose |
|-------|------|---------|
| `GameLaunchConfig` | game_config.py | Per-game launch configuration |
| `GameConfigManager` | game_config.py | Load/save game configs |
| `GameSetupDialog` | game_setup_dialog.py | UI for configuring game launches |

### Signals

| Widget | Signal | Description |
|--------|--------|-------------|
| `GameDetail` | `play_requested(Game)` | Play button clicked |
| `GameDetail` | `setup_requested(Game)` | Setup button clicked |
| `GameSetupDialog` | `config_saved(str, config)` | Config saved/removed |

## Game Links

Each game can have custom links to wikis, guides, forums, and other resources. Links are persisted across sessions.

### Usage

- Click the **Links** button in the detail panel to manage links
- Add links with a title (e.g., "PCGamingWiki") and URL
- Double-click a link to open it in the default browser
- The button shows the link count: "Links (3)"

### Persistence

Links stored in `~/.config/video_games_launcher/game_links.json`:

```json
{
  "the witcher 3: wild hunt": [
    {"title": "PCGamingWiki", "url": "https://pcgamingwiki.com/wiki/The_Witcher_3"},
    {"title": "Nexus Mods", "url": "https://nexusmods.com/witcher3"}
  ]
}
```

### Key Classes

| Class | File | Purpose |
|-------|------|---------|
| `GameLink` | game_links.py | Single link dataclass (title, url) |
| `GameLinksManager` | game_links.py | Load/save links per game |
| `LinksDialog` | links_dialog.py | UI for managing game links |

### Signals

| Widget | Signal | Description |
|--------|--------|-------------|
| `GameDetail` | `links_requested(Game)` | Links button clicked |
| `LinksDialog` | `links_changed()` | Links added/edited/deleted |

## Ludusavi Save Backup

The launcher integrates with [Ludusavi](https://github.com/mtkennerly/ludusavi) for save game backup and restore. This enables syncing save files across devices via Nextcloud.

### Features

- **Startup restore**: Automatically sync saves from Nextcloud when launcher starts
- **Auto-backup on game exit**: Backup saves when a game closes
- **Per-game backup/restore**: Buttons in the detail panel for manual operations
- **Global backup/restore**: Menu items for backing up/restoring all games

### Configuration

Settings stored in `~/.config/video_games_launcher/config.json`:

```json
{
  "ludusavi_backup_path": "~/Nextcloud/video_games/backups",
  "ludusavi_auto_backup": true,
  "ludusavi_restore_on_startup": true
}
```

### Ludusavi Config

The launcher auto-generates `~/.config/ludusavi/config.yaml` with:
- Backup path pointing to Nextcloud folder
- `~/.proton_prefixes` as additional Wine prefix root
- Simple (non-zipped) backup format for easy Nextcloud sync
- Single retention (current backup only)

### Menu Bar

The "Saves" menu provides:
- **Backup All Saves...**: Backup all game saves
- **Restore All Saves...**: Restore all game saves
- **Settings...**: Configure Ludusavi integration

### Key Classes

| Class | File | Purpose |
|-------|------|---------|
| `LudusaviManager` | ludusavi.py | Core backup/restore operations via CLI |
| `BackupInfo` | ludusavi.py | Backup status for a game |
| `OperationResult` | ludusavi.py | Result of backup/restore operation |
| `LudusaviProgressDialog` | ludusavi_progress_dialog.py | Progress dialog during operations |
| `LudusaviSettingsDialog` | ludusavi_settings_dialog.py | Settings configuration UI |

### Signals

| Widget | Signal | Description |
|--------|--------|-------------|
| `GameDetail` | `backup_requested(Game)` | Backup button clicked |
| `GameDetail` | `restore_requested(Game)` | Restore button clicked |
| `LudusaviProgressDialog` | `operation_finished(OperationResult)` | Operation completed |
| `LudusaviSettingsDialog` | `settings_changed()` | Settings saved |
| `LudusaviSettingsDialog` | `backup_all_requested()` | Backup All clicked |
| `LudusaviSettingsDialog` | `restore_all_requested()` | Restore All clicked |

### Dependencies

```bash
# Install Ludusavi (Arch Linux)
paru -S ludusavi

# Or via cargo
cargo install ludusavi
```

## Save Session Tracking

The launcher includes a git-like session tracking system for save game backups that detects and resolves conflicts when syncing across multiple machines via Nextcloud.

### How It Works

Each backup creates a session snapshot, forming a tree structure that enables conflict detection:

1. **On game exit**: After Ludusavi backup, a session snapshot is created
2. **On startup**: Before restoring, the system checks for diverged branches
3. **On conflict**: User chooses which save to keep via dialog

### Storage Structure

Uses machine-specific files to avoid Nextcloud sync conflicts:

```
~/Nextcloud/video_games/backups/Game Name/
├── sessions/
│   ├── <session_id_1>/          # Save files snapshot
│   │   └── drive-0/...
│   ├── <session_id_2>/          # Save files snapshot
│   │   └── drive-0/...
├── current_<machine_id_A>.json  # Machine A's current session pointer
├── current_<machine_id_B>.json  # Machine B's current session pointer
├── history_<machine_id_A>.json  # Machine A's session history
└── history_<machine_id_B>.json  # Machine B's session history
```

Each machine only writes to its own files, so Nextcloud never has to resolve conflicts. On startup, all machines' files are read and merged in memory to detect diverged branches.

### Pruning Heuristic

To conserve disk space, only two sessions are kept per game:
- **Current session** (branch tip)
- **Last synced session** (potential common ancestor for conflicts)

Intermediate sessions are pruned immediately after a new backup.

### Conflict Detection

On startup, the system checks if local and backup sessions have diverged:
- **Local is ancestor of backup** → Fast-forward, restore backup
- **Backup is ancestor of local** → Local is ahead, skip restore
- **Neither** → Divergence detected, show conflict dialog

### Key Classes

| Class | File | Purpose |
|-------|------|---------|
| `SaveSession` | save_sessions.py | Single session snapshot metadata |
| `SessionTree` | save_sessions.py | Full session history with ancestry |
| `ConflictInfo` | save_sessions.py | Conflict details (local, backup, ancestor) |
| `SessionManager` | save_sessions.py | Core session tracking operations |
| `SaveConflictDialog` | save_conflict_dialog.py | UI for conflict resolution |

### Machine Identification

- Reads from `/etc/machine-id` (Linux standard, stable across reboots)
- Falls back to UUID persisted in `~/.config/video_games_launcher/machine_id`
- Machine name from `socket.gethostname()`

## Exit After Launch (Memory Saving)

When `exit_after_launch` is enabled, the launcher uses `exec` to replace itself with the game process. This frees the launcher's ~160 MB of RAM while the game runs.

### How It Works

1. User clicks Play
2. Launcher cleans up (stops threads, closes DB)
3. `os.execvp()` replaces the launcher process with the game
4. Game runs (launcher memory is freed)
5. Game exits
6. Wrapper script restarts the launcher

### Usage

```bash
# Enable exit_after_launch
python -c "from launcher.core.config import Config; Config().exit_after_launch = True"

# Run with wrapper script (restarts launcher after game exits)
./launcher-loop.sh

# Or with gamescope
gamescope -- ./launcher-loop.sh
```

### Configuration

| Setting | Default | Description |
|---------|---------|-------------|
| `exit_after_launch` | `False` | If True, launcher exec's into game (frees memory) |

Press Ctrl+C in the launcher to stop the loop.

## Future Work (Not Implemented)

- **Big Picture Mode**: Fullscreen controller UI
- **Steam library import**: Auto-detect installed Steam games

## Dependencies

```
PyQt6>=6.5.0
requests>=2.28.0
pyyaml>=6.0
```

Install: `pip install -r launcher/requirements.txt`

External dependencies:
- `ludusavi` - for save game backup/restore (install via system package manager)

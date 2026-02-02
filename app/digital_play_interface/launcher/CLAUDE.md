# Game Launcher - Architecture Guide

> **AI Agent Instruction**: When adding features to the launcher, always update this CLAUDE.md file to document new widgets, signals, and functionality.

## Overview

A Steam-like game library UI built with PyQt6 that displays games from the scraper database. Features a sidebar with game list (with source color dots and icons), source filter dropdown, and a detail panel showing hero banners and rankings. Desktop mode only (Big Picture mode planned for future).

## Quick Start

```bash
source ~/video_games_venv/bin/activate
cd /home/maximilienleclei/Nextcloud/repos/arch/game_launcher
python -m launcher.main
```

## Architecture

The codebase is organized into subdirectories by purpose:

```
launcher/
├── main.py                      # Entry point
├── core/                        # Data/business layer
│   ├── data/                    # Data access & models
│   │   ├── models.py            # Game, Ranking, Source dataclasses
│   │   ├── source_metadata.py   # Source colors, names registry
│   │   ├── game_database.py     # LauncherDB - read-only DB access
│   │   ├── launcher_config.py   # Config + art directory paths
│   │   ├── cover_art.py         # CoverArtManager facade
│   │   ├── cover_art_fetcher.py # SteamGridDB network calls
│   │   └── cover_art_cache.py   # LRU cache for pixmaps
│   │
│   ├── integrations/            # External tools/services
│   │   ├── ludusavi.py          # LudusaviManager facade
│   │   ├── ludusavi_config.py   # Ludusavi config generation
│   │   ├── ludusavi_cli.py      # CLI subprocess wrapper
│   │   ├── nextcloud.py         # Sync status monitoring
│   │   ├── game_links.py        # Per-game links storage
│   │   └── game_config.py       # Per-game launch settings
│   │
│   ├── input/                   # Controller/input handling
│   │   ├── gamepad.py           # SDL2 controller
│   │   ├── game_monitor.py      # evdev kill combo
│   │   └── navigation.py        # Focus management
│   │
│   ├── process/                 # Game launching
│   │   └── process.py           # ProcessManager
│   │
│   ├── save_sessions/           # Cross-machine sync
│   │   ├── models.py            # SaveSession, SessionTree, etc.
│   │   ├── manager.py           # SessionManager facade
│   │   ├── storage.py           # File I/O operations
│   │   ├── tracker.py           # Session creation/restore
│   │   ├── sync_analyzer.py     # Conflict detection
│   │   └── utils.py             # Helpers
│   │
│   └── scrapers/                # Game rankings scrapers
│       ├── rankings_store.py    # Write to games.db
│       ├── runner.py            # Scraper entry point
│       └── sources/             # Per-website scrapers
│
├── features/                    # Feature orchestration
│   ├── save_sync.py             # Backup/restore logic
│   └── game_launch.py           # Game launching
│
├── ui/                          # Presentation layer (PyQt6)
│   ├── themes.py                # Steam dark theme
│   ├── widgets/
│   │   ├── game_detail.py       # GameDetail orchestrator
│   │   ├── rankings_table.py    # Rankings display widget
│   │   ├── game_links_section.py # Links management widget
│   │   ├── detail_buttons.py    # Button styling/focus
│   │   ├── hero_widget.py       # Hero background + logo
│   │   ├── sidebar.py           # Game list with search/filter
│   │   ├── cover_picker.py      # Art selection dialog
│   │   └── ...
│   └── desktop/
│       └── main_window.py       # DesktopMainWindow
│
└── tests/
```

## Key Imports

With the new structure, use these import patterns:

```python
# Data layer
from launcher.core.data import Game, LauncherDB, Config, CoverArtManager
from launcher.core.data import get_source_color, get_source_name, SOURCES

# Integrations
from launcher.core.integrations import LudusaviManager, GameLinksManager
from launcher.core.integrations import GameConfigManager, NextcloudMonitor

# Input
from launcher.core.input import NavigationManager, GamepadManager

# Process
from launcher.core.process import ProcessManager

# Save sessions
from launcher.core.save_sessions import SessionManager, SyncState

# Or import everything from core
from launcher.core import Game, Config, LauncherDB  # Re-exported for convenience
```

## Key Classes

### Core - Data Layer

| Class | File | Purpose |
|-------|------|---------|
| `Game` | data/models.py | Game with rankings, `source_count`, `best_rank` |
| `Ranking` | data/models.py | Single ranking entry |
| `Source` | data/models.py | Source metadata (id, name, color) |
| `LauncherDB` | data/game_database.py | Read-only DB access |
| `Config` | data/launcher_config.py | Persisted settings |
| `CoverArtManager` | data/cover_art.py | Lazy loading for art |

### Core - Integrations

| Class | File | Purpose |
|-------|------|---------|
| `LudusaviManager` | integrations/ludusavi.py | Save backup/restore |
| `GameLinksManager` | integrations/game_links.py | Per-game links |
| `GameConfigManager` | integrations/game_config.py | Launch configs |
| `NextcloudMonitor` | integrations/nextcloud.py | Sync status |

### Core - Save Sessions

| Class | File | Purpose |
|-------|------|---------|
| `SessionManager` | save_sessions/manager.py | Main facade |
| `SessionStorage` | save_sessions/storage.py | File I/O |
| `SessionTracker` | save_sessions/tracker.py | Create/restore |
| `SyncAnalyzer` | save_sessions/sync_analyzer.py | Conflict detection |

### UI Widgets

| Widget | File | Signals |
|--------|------|---------|
| `Sidebar` | sidebar.py | `game_selected(Game)`, `visible_games_changed(list)` |
| `GameDetail` | game_detail.py | `change_cover_requested(Game)`, `play_requested(Game)`, `setup_requested(Game)` |
| `RankingsTable` | rankings_table.py | - |
| `GameLinksSection` | game_links_section.py | - |
| `ButtonFocusManager` | detail_buttons.py | - |
| `CoverPickerDialog` | cover_picker.py | `hero_selected(QPixmap)`, `icon_selected(QPixmap)` |

## Sidebar Features

- **Search box**: Filters games by normalized title
- **Source filter dropdown**: Filter and sort by a specific source's rankings
- **Game list**: Shows source color dots (4x4 grid) + icon + title
- **Lazy icon loading**: Only loads icons for visible items (debounced on scroll)

## Data Flow

1. **Startup**: `DesktopMainWindow.__init__()` loads games from `LauncherDB`
2. **Startup restore**: If enabled, syncs saves from Nextcloud
3. **Display**: Games sorted by source_count (desc), shown in Sidebar
4. **Visible icons**: `visible_games_changed` signal triggers lazy loading
5. **Selection**: Click in sidebar → loads hero + logo → updates detail panel
6. **Source filter**: Dropdown filters to games in that source, sorted by rank
7. **Game exit**: If auto-backup enabled, saves are automatically backed up

## Art Assets (SteamGridDB)

| Type | Location | Usage |
|------|----------|-------|
| Heroes | `art/covers/{hash}.jpg` | Wide banners in detail panel |
| Logos | `art/logos/{hash}.png` | Game logos overlaid on hero |
| Icons | `art/icons/{hash}.png` | Small icons in sidebar (24px) |

### Lazy Loading

- **Heroes/Logos**: One at a time, evicted on game switch
- **Icons**: LRU cache with max 50 items

To enable SteamGridDB:
```python
from launcher.core.data import Config
Config().steamgriddb_api_key = "your_key"
```

## Theme System

Colors in `ui/themes.py`:
- `STEAM_DARK_BG = "#1b2838"` - main background
- `STEAM_DARK_BG_LIGHT = "#2a475e"` - panels
- `STEAM_TEXT = "#c7d5e0"` - primary text
- `STEAM_ACCENT = "#66c0f4"` - highlights

## Controller Support

| Input | Action |
|-------|--------|
| D-pad / Left stick | Navigate game list |
| A / Cross | Select / Confirm |
| B / Circle | Back |
| Start | Launch game |
| LB / RB | Previous/Next source filter |

**Kill Combo**: L3 + R3 + L2 + R2 (kills running game)

## Game Launching

Games configured via Setup dialog. Launch types:
- **Steam**: Launch via Steam App ID
- **Flatpak**: Launch Flatpak app
- **Executable**: Native Linux or Windows (via Proton)
- **Custom**: Any shell command

## Ludusavi Save Backup

- **Startup restore**: Auto-sync saves from Nextcloud
- **Auto-backup**: Backup saves when game closes
- **Manual operations**: Per-game backup/restore buttons

Settings in `~/.config/video_games_launcher/config.json`

## Save Session Tracking

Git-like session tracking for conflict detection across machines:

1. Each backup creates a session snapshot
2. On startup, checks for diverged branches
3. On conflict, user chooses which save to keep

Files are machine-specific to avoid Nextcloud sync conflicts.

## Extending the Launcher

### Adding a New Widget
1. Create widget in `ui/widgets/`
2. Add to `DesktopMainWindow._setup_ui()`
3. Connect signals in `_connect_signals()`
4. **Update this CLAUDE.md**

### Adding Settings
1. Add property to `Config` class in `core/data/launcher_config.py`
2. Properties auto-save via setter

## Dependencies

```
PyQt6>=6.5.0
requests>=2.28.0
pyyaml>=6.0
```

External: `ludusavi` (install via system package manager)

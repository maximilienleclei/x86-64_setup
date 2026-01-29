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
│   └── cover_art.py        # CoverArtManager - lazy loading for heroes, icons, logos
└── ui/                     # Presentation layer (PyQt6)
    ├── themes.py           # Steam dark theme constants + stylesheet
    ├── widgets/
    │   ├── game_detail.py  # GameDetail (hero with logo overlay, blurred section, rankings)
    │   ├── sidebar.py      # Sidebar (search, source filter, game list with dots/icons)
    │   └── cover_picker.py # CoverPickerDialog (tabbed: heroes + icons)
    └── desktop/
        └── main_window.py  # DesktopMainWindow (sidebar + detail)
```

## Key Classes

### Core

| Class | File | Purpose |
|-------|------|---------|
| `Game` | models.py | Game with rankings, has `source_count`, `best_rank`, `source_ids` properties |
| `Ranking` | models.py | Single ranking entry (source_id, rank, rating, plays, etc.) |
| `Source` | models.py | Source metadata (id, name, color) |
| `LauncherDB` | database.py | Read-only DB access, `get_all_games()`, `search_games(query)` |
| `Config` | config.py | Persisted settings including `steamgriddb_api_key` |
| `CoverArtManager` | cover_art.py | Lazy loading for heroes, icons, and logos with LRU cache |

### UI Widgets

| Widget | File | Signals |
|--------|------|---------|
| `Sidebar` | sidebar.py | `game_selected(Game)`, `visible_games_changed(list)` |
| `GameDetail` | game_detail.py | `change_cover_requested(Game)` |
| `CoverPickerDialog` | cover_picker.py | `hero_selected(QPixmap)`, `icon_selected(QPixmap)` |
| `DesktopMainWindow` | main_window.py | Orchestrates sidebar + detail, handles art picker |

## Sidebar Features

- **Search box**: Filters games by normalized title
- **Source filter dropdown**: Filter and sort by a specific source's rankings
- **Game list**: Shows source color dots (4x4 grid) + icon + title
- **Lazy icon loading**: Only loads icons for visible items (debounced on scroll)

### Source Color Dots

Each game row shows a 4x4 grid of dots (14 sources) indicating which rankings the game appears in. Dot colors are defined in `core/sources.py`.

## Data Flow

1. **Startup**: `DesktopMainWindow.__init__()` loads games from `LauncherDB` (instant, no art loading)
2. **Display**: Games sorted by source_count (desc), shown in Sidebar
3. **Visible icons**: `visible_games_changed` signal triggers lazy loading of visible icons
4. **Selection**: Click in sidebar → loads hero + logo on-demand → updates detail panel with blurred background
5. **Source filter**: Dropdown filters to games in that source, sorted by rank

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

## Future Work (Not Implemented)

- **Game Launching**: Map games to Steam IDs, Flatpak apps, or custom commands
- **Big Picture Mode**: Fullscreen controller UI with InputPlumber DBus integration
- **Gamescope Integration**: Launch with gamescope for Steam Deck

## Dependencies

```
PyQt6>=6.5.0
requests>=2.28.0
```

Install: `pip install -r launcher/requirements.txt`

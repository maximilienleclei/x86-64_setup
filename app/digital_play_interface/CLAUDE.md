# Video Games Ranking Database & Launcher

## Project Overview

This project has two main goals:
1. **Scrape and aggregate game rankings** from multiple sources into a unified database
2. **Build a game launcher** with controller support for KDE desktop and gamescope (Steam Deck / handheld Linux)

The launcher will display games in a grid with colored indicators showing which ranking lists each game appears on. When a game is selected, the user sees its rankings across all sources.

## Current State

### Completed
- Database schema with per-source historical tracking (current + previous per source)
- Scraper framework with modular per-source scrapers
- 14 working scrapers across 8 websites
- Title normalization for cross-source matching
- Caching system to avoid re-fetching data
- **Launcher UI** (PyQt6) with:
  - Sidebar with search, source filter, and game list with source color dots
  - Detail panel with hero banners and rankings table
  - Lazy loading for art (heroes and icons from SteamGridDB)
  - Art picker for customizing game artwork

### Working Scrapers

| Source | Scraper ID | Description | Games |
|--------|-----------|-------------|-------|
| Backloggd | `backloggd_rating` | Top-rated games (3K+ plays filter) | 200 |
| Backloggd | `backloggd_popularity` | Most-played games | 200 |
| Gamalytic | `gamalytic_popularity` | Games by copies sold | 200 |
| Gamalytic | `gamalytic_revenue` | Games by revenue | 200 |
| Grouvee | `grouvee` | Top 250 rated games | 200 |
| HLTB | `hltb_completed` | Most completed games | 50 |
| HLTB | `hltb_reviews` | Most reviewed games | 50 |
| HLTB | `hltb_rating` | Best rated (300+ completions filter) | ~43 |
| SteamDB | `steamdb_rating` | Top rated (10K+ reviews filter) | ~160 |
| SteamDB | `steamdb_reviews` | Most reviewed games | 200 |
| SteamDB | `steamdb_peak` | Highest peak players | 200 |
| Steam250 | `steam250_top250` | Top 250 rated | 200 |
| Steam250 | `steam250_reviews` | Most reviewed | 200 |
| Wikipedia | `wikipedia_bestselling` | Best-selling games (copies sold) | 50 |

### Not Yet Implemented
- Game launching (mapping games to Steam IDs, Flatpak apps, launch commands)
- Big Picture mode with controller support (InputPlumber DBus)
- Gamescope integration for Steam Deck

## Git Workflow

**Always create a new branch for each feature or bug fix.** Never commit directly to `main`.

### Branch Naming

- Features: `feature/<short-description>` (e.g., `feature/ludusavi-backup`)
- Bug fixes: `fix/<short-description>` (e.g., `fix/proton-launch-crash`)
- Refactoring: `refactor/<short-description>` (e.g., `refactor/game-config`)

### Workflow

```bash
# 1. Create and switch to a new branch
git checkout -b feature/my-new-feature

# 2. Make changes and commit
git add <files>
git commit -m "Add feature description"

# 3. Push branch to remote (if applicable)
git push -u origin feature/my-new-feature

# 4. ALWAYS let the user test before merging
# 5. When approved, merge to main
git checkout main
git merge feature/my-new-feature

# 6. Delete the branch after merging
git branch -d feature/my-new-feature
```

**Important**: Always let the user test changes before merging to main. Do not merge without explicit approval.

### Commit Messages

Follow the existing style:
- Start with a verb: "Add", "Fix", "Update", "Remove", "Refactor"
- Keep the first line under 70 characters
- Use bullet points in the body for multiple changes

Examples:
```
Add Ludusavi save backup integration

- Integrate Ludusavi for save game backup/restore
- Add startup restore and auto-backup on game exit
- Add Saves menu with settings dialog
```

```
Fix Proton launch command for non-Steam games
```

## Architecture

```
game_launcher/
├── launcher/                      # The application
│   ├── main.py                    # Entry point
│   ├── features/                  # Feature orchestration
│   │   ├── save_sync.py           # Backup/restore logic
│   │   └── game_launch.py         # Game launching
│   ├── core/                      # Business logic layer
│   │   ├── data/                  # Data access & models
│   │   │   ├── models.py          # Game, Ranking, Source dataclasses
│   │   │   ├── source_metadata.py # Source colors, names
│   │   │   ├── game_database.py   # LauncherDB - read from games.db
│   │   │   ├── launcher_config.py # Config & art directory paths
│   │   │   ├── cover_art.py       # CoverArtManager
│   │   │   ├── cover_art_fetcher.py  # SteamGridDB API
│   │   │   └── cover_art_cache.py # LRU cache
│   │   ├── integrations/          # External tools
│   │   │   ├── ludusavi.py        # Save backup/restore
│   │   │   ├── ludusavi_config.py # Config generation
│   │   │   ├── ludusavi_cli.py    # CLI wrapper
│   │   │   ├── nextcloud.py       # Sync status
│   │   │   ├── game_links.py      # Per-game links
│   │   │   └── game_config.py     # Launch configs
│   │   ├── input/                 # Controller handling
│   │   │   ├── gamepad.py         # SDL2 controller
│   │   │   ├── game_monitor.py    # evdev kill combo
│   │   │   └── navigation.py      # Focus management
│   │   ├── process/               # Game launching
│   │   │   └── process.py         # ProcessManager
│   │   ├── save_sessions/         # Cross-machine sync
│   │   │   ├── models.py          # SaveSession, etc.
│   │   │   ├── manager.py         # SessionManager facade
│   │   │   ├── storage.py         # File I/O
│   │   │   ├── tracker.py         # Session creation
│   │   │   └── sync_analyzer.py   # Conflict detection
│   │   └── scrapers/              # Ranking data collection
│   │       ├── rankings_store.py  # Write to games.db
│   │       ├── runner.py          # Scraper entry point
│   │       └── sources/           # Per-website scrapers
│   ├── ui/                        # PyQt6 interface
│   │   ├── themes.py              # Steam dark theme
│   │   ├── desktop/main_window.py # Main window
│   │   └── widgets/               # UI components
│   │       ├── game_detail.py     # Detail panel
│   │       ├── rankings_table.py  # Rankings widget
│   │       ├── sidebar.py         # Game list
│   │       └── ...
│   └── tests/
├── data/                          # Shared data files
│   ├── games.db                   # Game rankings database
│   └── scraper_cache.json         # Cached scraper data
├── art/                           # Downloaded artwork
├── docs/                          # Documentation
└── launcher-loop.sh               # Run script
```

## Database Schema

```sql
games (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    normalized_title TEXT NOT NULL UNIQUE
)

rankings (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    rank INTEGER NOT NULL,
    rating REAL,
    plays INTEGER,
    copies_sold INTEGER,
    revenue INTEGER,
    is_current INTEGER DEFAULT 1,  -- 1=current, 0=previous
    scraped_at TEXT NOT NULL,
    UNIQUE(game_id, source, is_current)
)
```

- **Per-source rotation**: Each source maintains its own current/previous independently
- Running a scraper only affects that source's data, not others
- Each source fills only its relevant columns (e.g., Backloggd fills `rating`/`plays`, Gamalytic fills `copies_sold`/`revenue`)
- Games are matched across sources via `normalized_title`

## Running Scrapers

```bash
source ~/video_games_venv/bin/activate

# Run from project root
python -m launcher.core.scrapers.runner backloggd_rating
python -m launcher.core.scrapers.runner steamdb_rating

# Run all scrapers
python -m launcher.core.scrapers.runner
```

**Note**: SteamDB has Cloudflare protection. Run each SteamDB scraper separately.

Available scraper IDs:
- `backloggd_rating`, `backloggd_popularity`
- `gamalytic_popularity`, `gamalytic_revenue`
- `grouvee`
- `hltb_completed`, `hltb_reviews`, `hltb_rating`
- `steamdb_rating`, `steamdb_reviews`, `steamdb_peak`
- `steam250_top250`, `steam250_reviews`
- `wikipedia_bestselling`

## Adding a New Scraper

1. Create a new file in `scrapers/` (e.g., `scrapers/wikipedia.py`)
2. Subclass `BaseScraper` and implement:
   - `SOURCE_ID`: unique identifier (e.g., `"wikipedia_bestselling"`)
   - `SOURCE_NAME`: display name (e.g., `"Wikipedia (Best Selling)"`)
   - `SOURCE_COLOR`: hex color for UI (e.g., `"#4CAF50"`)
   - `scrape()`: returns `list[ScrapedGame]`
3. Import and add to `SCRAPERS` list in `scrape.py`

Example:
```python
from . import BaseScraper, ScrapedGame

class WikipediaScraper(BaseScraper):
    SOURCE_ID = "wikipedia_bestselling"
    SOURCE_NAME = "Wikipedia (Best Selling)"
    SOURCE_COLOR = "#4CAF50"

    def scrape(self) -> list[ScrapedGame]:
        # ... scraping logic ...
        return [ScrapedGame(title="Game Name", rank=1)]
```

## Title Normalization

The `normalize_title()` function ensures games match across sources:
- Converts to lowercase
- Normalizes apostrophes (`'` → `'`)
- Converts Roman numerals to Arabic (`III` → `3`, `VII` → `7`)
- Removes edition suffixes (`: Definitive Edition`, `- Remastered`)
- Removes trademark symbols (™®©)
- Removes trailing parenthetical content (`(2020)`)

Example:
```
"Baldur's Gate III"           → "baldur's gate 3"
"Final Fantasy VII: Remake"   → "final fantasy 7: remake"
"The Witcher 3: Wild Hunt"    → "the witcher 3: wild hunt"
```

## Per-Source Rotation

When you run a scraper:
1. `rotate_source(source)` is called:
   - Deletes previous data for that source
   - Moves current → previous for that source
2. New rankings are inserted as current
3. Other sources are unaffected

This allows running scrapers independently without losing data from other sources.

## Key Design Decisions

- **200 games max per source**: Keeps the database focused on top games
- **Per-source rotation**: Run scrapers independently without data loss
- **Filtering by engagement**:
  - Backloggd Rating: 3K+ plays minimum
  - HLTB Rating: 300+ completions minimum
  - SteamDB Rating: 10K+ reviews minimum
- **Gamalytic uses CSV export**: The web UI uses virtual scrolling, so we copy CSV to clipboard page-by-page
- **Clipboard permissions**: Browser context needs `clipboard-read` and `clipboard-write` for Gamalytic
- **SteamDB Cloudflare**: Creates fresh browser context per scraper to avoid blocking
- **First-seen title wins**: Display title comes from whichever source scraped the game first

## Launcher

The launcher is a PyQt6 application. See `launcher/CLAUDE.md` for full documentation.

```bash
source ~/video_games_venv/bin/activate
python -m launcher.main
```

### Implemented Features
- Sidebar with search box and source filter dropdown
- Source color dots (4x4 grid) showing which rankings each game appears in
- Detail view with hero banner and rankings table
- Lazy loading for artwork (instant startup, loads on-demand)
- SteamGridDB integration for fetching/changing art

### Not Yet Implemented
- Game launching (map games to Steam IDs, Flatpak apps, commands)
- Controller navigation via InputPlumber (DBus)
- Big Picture mode for Steam Deck / gamescope

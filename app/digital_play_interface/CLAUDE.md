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
video_games/
├── scrape.py              # Main scraper runner
├── database.py            # SQLite database with per-source rotation
├── scrapers/
│   ├── __init__.py        # BaseScraper, ScrapedGame, normalize_title()
│   ├── backloggd.py       # Backloggd Rating & Popularity scrapers
│   ├── gamalytic.py       # Gamalytic Popularity & Revenue scrapers
│   ├── grouvee.py         # Grouvee Top 250 scraper
│   ├── hltb.py            # HLTB Completed, Reviews & Rating scrapers
│   ├── steamdb.py         # SteamDB Rating, Reviews & Peak scrapers
│   ├── steam250.py        # Steam250 Top 250 & Reviews scrapers
│   └── wikipedia.py       # Wikipedia Best-Selling scraper
├── scraper_cache.json     # Cached data (play counts, ratings) to speed up re-scrapes
├── games.db               # SQLite database
├── art/                   # Downloaded artwork (gitignored)
│   ├── covers/            # Hero banners
│   └── icons/             # Game icons
└── launcher/              # PyQt6 game library UI (see launcher/CLAUDE.md)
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
# Activate the virtual environment
source ~/video_games_venv/bin/activate

# Run specific scrapers (recommended)
python scrape.py backloggd_rating
python scrape.py steamdb_rating steamdb_reviews steamdb_peak

# Run all scrapers (takes a while)
python scrape.py
```

**Note**: SteamDB has Cloudflare protection. Run each SteamDB scraper in separate invocations:
```bash
python scrape.py steamdb_rating
python scrape.py steamdb_reviews
python scrape.py steamdb_peak
```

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

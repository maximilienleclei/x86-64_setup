# Video Games Ranking Database & Launcher

## Project Overview

This project has two main goals:
1. **Scrape and aggregate game rankings** from multiple sources into a unified database
2. **Build a game launcher** with controller support for KDE desktop and gamescope (Steam Deck / handheld Linux)

The launcher will display games in a grid with colored indicators showing which ranking lists each game appears on. When a game is selected, the user sees its rankings across all sources.

## Current State

### Completed
- Database schema with historical tracking (current + previous scrape runs)
- Scraper framework with modular per-source scrapers
- Working scrapers:
  - **Backloggd (Rating)**: Top-rated games, filtered by 3K+ plays, captures rating (e.g., 4.63/5) and play count
  - **Backloggd (Popularity)**: Most-played games, captures rating and play count
  - **Gamalytic (Popularity)**: Games sorted by copies sold, captures copies_sold and revenue
  - **Gamalytic (Revenue)**: Games sorted by revenue, captures copies_sold and revenue
- Title normalization for cross-source matching (Roman numerals → Arabic, apostrophe variants, edition suffixes)
- Caching system to avoid re-fetching data

### Not Yet Implemented
- Game launcher UI (planned: Python + PyQt6, controller support via InputPlumber)
- Additional scrapers: Steam250, SteamDB, Grouvee, HLTB, Wikipedia
- Cover art fetching (likely SteamGridDB)
- Game launch configuration (mapping games to Steam IDs, Flatpak apps, etc.)

## Architecture

```
video_games/
├── scrape.py              # Main scraper runner
├── database.py            # SQLite database with games, rankings, scrape_runs
├── scrapers/
│   ├── __init__.py        # BaseScraper, ScrapedGame, normalize_title()
│   ├── backloggd.py       # Backloggd Rating & Popularity scrapers
│   └── gamalytic.py       # Gamalytic Popularity & Revenue scrapers
├── scraper_cache.json     # Cached data (play counts, ratings) to speed up re-scrapes
├── games.db               # SQLite database
└── launcher/              # (Not yet created) Game launcher UI
```

## Database Schema

```sql
games (
    id, title, normalized_title UNIQUE
)

scrape_runs (
    id, timestamp, is_current, is_previous
)

rankings (
    id, game_id, source, rank, rating, plays, copies_sold, revenue, scrape_run_id
    UNIQUE(game_id, source, scrape_run_id)
)
```

- Only **two scrape runs** are kept: current and previous (for tracking ranking changes)
- Each source fills only its relevant columns (e.g., Backloggd fills `rating`/`plays`, Gamalytic fills `copies_sold`/`revenue`)
- Games are matched across sources via `normalized_title`

## Running Scrapers

```bash
# Activate the virtual environment
source ~/video_games_venv/bin/activate

# Run all scrapers
python scrape.py

# Run specific scrapers
python scrape.py backloggd_rating backloggd_popularity
python scrape.py gamalytic_popularity gamalytic_revenue
```

Available scraper IDs:
- `backloggd_rating`
- `backloggd_popularity`
- `gamalytic_popularity`
- `gamalytic_revenue`

## Adding a New Scraper

1. Create a new file in `scrapers/` (e.g., `scrapers/steam250.py`)
2. Subclass `BaseScraper` and implement:
   - `SOURCE_ID`: unique identifier (e.g., `"steam250_top250"`)
   - `SOURCE_NAME`: display name (e.g., `"Steam250 (Top 250)"`)
   - `SOURCE_COLOR`: hex color for UI (e.g., `"#4CAF50"`)
   - `scrape()`: returns `list[ScrapedGame]`
3. Import and add to `SCRAPERS` list in `scrape.py`

Example:
```python
from . import BaseScraper, ScrapedGame

class Steam250Scraper(BaseScraper):
    SOURCE_ID = "steam250_top250"
    SOURCE_NAME = "Steam250 (Top 250)"
    SOURCE_COLOR = "#4CAF50"

    def scrape(self) -> list[ScrapedGame]:
        # ... scraping logic ...
        return [ScrapedGame(title="Game Name", rank=1, rating=97.5)]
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

## Scrape Run Lifecycle

1. `start_scrape_run()` creates a new pending run
2. Scrapers run and store rankings with that run ID
3. On success, `finalize_scrape_run()`:
   - Deletes old previous run
   - Moves current → previous
   - Marks new run as current
4. On failure, previous data is preserved

## Key Design Decisions

- **200 games max per source**: Keeps the database focused on top games
- **3K plays minimum for Backloggd Rating**: Filters out games with too few ratings to be meaningful
- **Gamalytic uses CSV export**: The web UI uses virtual scrolling, so we copy CSV to clipboard page-by-page
- **Clipboard permissions**: Browser context needs `clipboard-read` and `clipboard-write` for Gamalytic
- **First-seen title wins**: Display title comes from whichever source scraped the game first

## Planned Launcher Features

- Grid UI with game cover art
- Colored dots per source a game appears on
- Detail view showing rankings across all sources
- Controller navigation via InputPlumber (DBus)
- Launch games with gamescope (when in game mode) or directly (KDE desktop)
- XDG-compliant config in `~/.config/`

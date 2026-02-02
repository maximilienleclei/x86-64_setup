# Game Launcher - Architecture Overview

## Project Structure

```
game_launcher/
├── launcher/                  # The application
│   ├── main.py                # Entry point
│   ├── features/              # Feature orchestration
│   │   ├── save_sync.py       # Backup/restore logic
│   │   └── game_launch.py     # Game launching
│   ├── core/                  # Business logic
│   │   ├── scrapers/          # Ranking data collection
│   │   │   ├── runner.py      # Scraper entry point
│   │   │   ├── database.py    # Write to games.db
│   │   │   └── sources/       # Per-website scrapers
│   │   ├── save_sessions/     # Sync conflict detection
│   │   ├── database.py        # Read from games.db
│   │   ├── config.py          # Settings
│   │   └── ...
│   ├── ui/                    # PyQt6 interface
│   │   ├── widgets/           # UI components
│   │   └── desktop/           # Main window
│   └── tests/
├── data/                      # Shared data files
│   ├── games.db               # Game rankings database
│   ├── scraper_cache.json     # Cached scraper data
│   └── aliases.json           # Game title aliases
├── docs/                      # Documentation
├── art/                       # Game artwork cache
├── launcher-loop.sh           # Run script
└── CLAUDE.md                  # AI instructions
```

## Feature Map

| "I want to..." | Look in... |
|----------------|------------|
| Change save sync | `launcher/features/save_sync.py` |
| Change game launching | `launcher/features/game_launch.py` |
| Add a scraper | `launcher/core/scrapers/sources/` |
| Run scrapers | `launcher/core/scrapers/runner.py` |
| Change the UI | `launcher/ui/widgets/` |
| Add a setting | `launcher/core/config.py` |

## Data Flow

```
SCRAPERS                     DATABASE                    LAUNCHER
────────                     ────────                    ────────
runner.py ──writes──► data/games.db ◄──reads── database.py
```

## Sync States

| State | Meaning | Action |
|-------|---------|--------|
| NO_BACKUP | No backup exists | None |
| SYNCED | Local = Backup | None |
| LOCAL_AHEAD | Dirty flag exists | Auto-backup |
| BACKUP_AHEAD | Other machine ahead | Auto-restore |
| CONFLICT | Both have changes | Show dialog |

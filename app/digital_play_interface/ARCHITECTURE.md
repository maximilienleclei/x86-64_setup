# Game Launcher - Architecture Overview

> **Purpose**: Give you a clear mental map of the codebase.

## The Big Picture

```
game_launcher/
├── 📊 SCRAPERS (data collection - rarely touched)
│   ├── scrape.py          # Run to fetch rankings
│   ├── database.py        # Write to games.db
│   └── scrapers/          # One file per website
│
└── 🎮 LAUNCHER (the app)
    └── launcher/          # PyQt6 application
```

---

## Launcher Structure

```
launcher/
├── main.py              # Entry point (68 lines)
│
├── features/         # Feature orchestration (NEW)
│   ├── save_sync.py     # Backup/restore/conflict (195 lines)
│   └── game_launch.py   # Game launching (124 lines)
│
├── core/                # Business logic (no UI)
│   ├── config.py        # App settings
│   ├── database.py      # Read games.db
│   ├── models.py        # Game, Ranking dataclasses
│   ├── sources.py       # Source colors/names
│   ├── ludusavi.py      # Ludusavi CLI wrapper
│   ├── save_sessions.py # Session tracking (large but focused)
│   ├── game_config.py   # Per-game launch settings
│   ├── process.py       # Game process management
│   ├── cover_art.py     # Art loading + SteamGridDB
│   ├── nextcloud.py     # Nextcloud status
│   ├── navigation.py    # Controller navigation
│   ├── gamepad.py       # SDL2 input
│   └── game_monitor.py  # Kill combo (evdev)
│
├── ui/
│   ├── themes.py        # Colors/stylesheet
│   ├── desktop/
│   │   └── main_window.py  # Main window (405 lines)
│   └── widgets/         # UI components
│       ├── sidebar.py
│       ├── game_detail.py
│       └── ... (dialogs)
│
└── tests/               # Pytest tests
```

---

## Feature Map

| "I want to..." | Look in... |
|----------------|------------|
| Change save backup/restore | `features/save_sync.py` |
| Change game launching | `features/game_launch.py` |
| Change sync state detection | `core/save_sessions.py` |
| Change what the UI shows | `ui/widgets/*.py` |
| Change art loading | `core/cover_art.py` |
| Add a setting | `core/config.py` |

---

## Controllers Explained

Controllers sit between the UI and core logic. They handle async operations and emit signals.

### SaveSyncController
- `check_status_and_sync(game_title)` - Check sync state, auto-backup/restore
- `backup_game(game_title)` - Backup a game (async)
- `restore_game(game_title)` - Restore a game (async)
- `run_startup_sync()` - Sync all games at startup
- Emits: `status_changed`, `conflict_detected`

### GameLaunchController
- `launch(game_title, normalized_title)` - Launch a game
- Handles Nextcloud sync wait before launch
- Handles exit_after_launch mode
- Emits: `launch_started`, `launch_failed`

---

## Sync States

| State | Meaning | Action |
|-------|---------|--------|
| `NO_BACKUP` | No backup exists | None |
| `SYNCED` | Local = Backup | None |
| `LOCAL_AHEAD` | Dirty flag exists | Auto-backup |
| `BACKUP_AHEAD` | Other machine ahead | Auto-restore |
| `CONFLICT` | Both have changes | Show dialog |

---

## Files You Can Ignore

Stable, rarely need changes:
- `core/models.py` - Just dataclasses
- `core/sources.py` - Just colors
- `core/database.py` - Just SQL
- `ui/themes.py` - Just CSS
- `scrapers/` - Only run manually

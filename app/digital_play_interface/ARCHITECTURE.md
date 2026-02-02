# Game Launcher - Architecture Overview

## The Big Picture

```
game_launcher/
├── 📊 SCRAPERS (data collection - run manually)
│   ├── scrape.py
│   ├── database.py
│   └── scrapers/
│
└── 🎮 LAUNCHER (the app)
    └── launcher/
```

---

## Launcher Structure

```
launcher/
├── main.py                    # Entry point (68 lines)
│
├── features/                  # Feature orchestration
│   ├── save_sync.py           # Backup/restore/conflict (195 lines)
│   └── game_launch.py         # Game launching (124 lines)
│
├── core/                      # Business logic (no UI)
│   ├── config.py              # App settings
│   ├── database.py            # Read games.db
│   ├── models.py              # Game, Ranking dataclasses
│   ├── sources.py             # Source colors/names
│   │
│   ├── save_sessions/         # Session tracking (split into folder)
│   │   ├── models.py          # SyncState, SaveSession, etc.
│   │   ├── utils.py           # sanitize_game_title, machine ID
│   │   └── manager.py         # SessionManager
│   │
│   ├── ludusavi.py            # Ludusavi CLI wrapper
│   ├── cover_art.py           # Art loading + SteamGridDB
│   ├── game_config.py         # Per-game launch settings
│   ├── process.py             # Game process management
│   ├── nextcloud.py           # Nextcloud status
│   ├── navigation.py          # Controller navigation
│   ├── gamepad.py             # SDL2 input
│   └── game_monitor.py        # Kill combo (evdev)
│
├── ui/
│   ├── themes.py              # Colors/stylesheet
│   ├── desktop/
│   │   └── main_window.py     # Main window (405 lines)
│   └── widgets/
│       ├── hero_widget.py     # Hero background with blur
│       ├── sidebar.py         # Game list
│       ├── game_detail.py     # Detail panel
│       ├── cover_picker.py    # Art picker dialog
│       ├── game_setup_dialog.py
│       └── ... (other dialogs)
│
└── tests/
    └── test_save_sessions.py
```

---

## Feature Map

| "I want to..." | Look in... |
|----------------|------------|
| Change save backup/restore | `features/save_sync.py` |
| Change game launching | `features/game_launch.py` |
| Change sync state detection | `core/save_sessions/manager.py` |
| Change session data models | `core/save_sessions/models.py` |
| Change the game list UI | `ui/widgets/sidebar.py` |
| Change the detail panel | `ui/widgets/game_detail.py` |
| Change the hero/logo display | `ui/widgets/hero_widget.py` |
| Change art loading | `core/cover_art.py` |
| Add a setting | `core/config.py` |

---

## Key Concepts

### Save Sync States
| State | Meaning | Action |
|-------|---------|--------|
| `NO_BACKUP` | No backup exists | None |
| `SYNCED` | Local = Backup | None |
| `LOCAL_AHEAD` | Dirty flag exists | Auto-backup |
| `BACKUP_AHEAD` | Other machine ahead | Auto-restore |
| `CONFLICT` | Both have changes | Show dialog |

### Controllers vs Gamepad
- `features/` = High-level feature orchestration
- `core/gamepad.py` = Physical game controller input

---

## File Size Summary

After refactoring, no file exceeds 652 lines:
- Largest: `game_detail.py` (652) - Complex UI widget
- Most files: 100-400 lines

---

## Files You Can Ignore

Stable, rarely need changes:
- `core/models.py`, `core/sources.py`, `core/database.py`
- `ui/themes.py`
- `scrapers/`

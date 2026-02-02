# Game Launcher - Architecture Overview

> **Purpose**: Give you (the human) a clear mental map of the codebase.

## The Big Picture

This project has **two separate things** in one repo:

```
game_launcher/
├── 📊 SCRAPERS (data collection - rarely touched)
│   ├── scrape.py          # Run this to fetch rankings
│   ├── database.py        # Write rankings to games.db
│   └── scrapers/          # One file per website
│
└── 🎮 LAUNCHER (the app you use daily)
    └── launcher/          # PyQt6 application
```

---

## The Launcher: What It Does

The launcher has **5 main features**:

| Feature | What it does | Status |
|---------|--------------|--------|
| 1. **Browse Games** | Show list of games with rankings | ✅ Working |
| 2. **Launch Games** | Run Steam/Flatpak/exe games | ✅ Working |
| 3. **Save Sync** | Backup/restore saves via Ludusavi + Nextcloud | ✅ Working (complex) |
| 4. **Art Management** | Fetch/change game art from SteamGridDB | ✅ Working |
| 5. **Controller Support** | Navigate with gamepad, kill-combo | ✅ Working |

---

## Current File Structure

```
launcher/
├── main.py                 # Entry point (68 lines) ✅ Clean
│
├── core/                   # Business logic (no UI)
│   ├── config.py           # App settings (159 lines) ✅ Clean
│   ├── database.py         # Read games.db (208 lines) ✅ Clean
│   ├── models.py           # Game, Ranking dataclasses ✅ Clean
│   ├── sources.py          # Source colors/names ✅ Clean
│   │
│   ├── cover_art.py        # Art loading + SteamGridDB (500 lines) ⚠️ Large
│   ├── ludusavi.py         # Backup/restore CLI wrapper (570 lines) ⚠️ Large
│   ├── save_sessions.py    # Conflict detection (913 lines) ⚠️ Very large
│   │
│   ├── game_config.py      # Per-game launch settings (197 lines) ✅ Clean
│   ├── game_links.py       # Per-game URLs (small) ✅ Clean
│   ├── process.py          # Launch games (268 lines) ✅ Clean
│   │
│   ├── gamepad.py          # SDL2 controller input (347 lines)
│   ├── game_monitor.py     # evdev kill-combo (223 lines)
│   ├── navigation.py       # Focus management (215 lines)
│   └── nextcloud.py        # Nextcloud status (184 lines)
│
└── ui/                     # Presentation (PyQt6)
    ├── themes.py           # Colors/stylesheet ✅ Clean
    │
    ├── desktop/
    │   └── main_window.py  # THE GOD OBJECT (1152 lines) 🔴 Problem
    │
    └── widgets/            # UI components
        ├── sidebar.py              # Game list (508 lines)
        ├── game_detail.py          # Detail panel (871 lines) ⚠️ Large
        ├── cover_picker.py         # Art picker dialog (465 lines)
        ├── game_setup_dialog.py    # Launch config dialog (406 lines)
        ├── links_dialog.py         # Game links dialog (395 lines)
        ├── save_conflict_dialog.py # Conflict resolution (329 lines)
        ├── ludusavi_*.py           # Backup UI widgets
        └── nextcloud_status.py     # Nextcloud indicator
```

---

## The Problem: main_window.py

`main_window.py` is a **1152-line god object** that handles everything:

| Responsibility | Lines | Should be... |
|---------------|-------|--------------|
| Window setup | ~50 | Stay here |
| Game selection/display | ~100 | Stay here |
| Art loading callbacks | ~50 | Move to ArtController |
| **Ludusavi backup/restore** | ~300 | Move to SaveSyncController |
| **Conflict resolution** | ~150 | Move to SaveSyncController |
| Game launching | ~150 | Move to LaunchController |
| Controller navigation | ~100 | Move to NavigationController |
| Nextcloud management | ~50 | Move to SaveSyncController |

---

## Proposed Refactoring: Controllers

Split the god object into focused **controllers**:

```
launcher/
├── controllers/                    # NEW: orchestration layer
│   ├── __init__.py
│   ├── save_sync_controller.py     # All Ludusavi/Nextcloud/conflict logic
│   ├── launch_controller.py        # Game launching logic
│   └── art_controller.py           # Art loading/changing logic
│
└── ui/desktop/
    └── main_window.py              # Now just wires things together (~300 lines)
```

### What each controller does:

**SaveSyncController** (~400 lines):
- Startup restore flow
- Auto-backup on game exit
- Conflict detection and resolution
- Nextcloud sync waiting
- All the `_auto_backup_*`, `_auto_restore_*`, `_resolve_conflict_*` methods

**LaunchController** (~150 lines):
- Game launching logic
- Proton/Steam/Flatpak handling
- Pre-launch checks (Nextcloud sync wait)
- Post-launch callbacks

**ArtController** (~100 lines):
- Hero/icon/logo loading callbacks
- Art picker coordination
- Visible games lazy loading

**main_window.py** (~300 lines):
- Create UI widgets
- Wire controllers to widgets via signals
- Handle navigation events

---

## Feature Map: Where to Find Things

| "I want to..." | Look in... |
|----------------|------------|
| Change how games are displayed | `ui/widgets/sidebar.py`, `ui/widgets/game_detail.py` |
| Change game launching | `core/process.py`, `core/game_config.py` |
| Change save backup logic | `core/ludusavi.py`, `core/save_sessions.py` |
| Change sync state detection | `core/save_sessions.py` (get_sync_state) |
| Change conflict dialog | `ui/widgets/save_conflict_dialog.py` |
| Change art loading | `core/cover_art.py` |
| Change controller input | `core/gamepad.py`, `core/navigation.py` |
| Add a new settings | `core/config.py` |

---

## Data Flow Diagrams

### On Startup:
```
main.py
  → DesktopMainWindow.__init__()
    → Load games from games.db
    → Show window
    → run_startup_restore()
      → For each game with backup:
        → get_sync_state()
        → If BACKUP_AHEAD: restore
        → If LOCAL_AHEAD: backup
        → If CONFLICT: queue dialog
```

### On Game Selection:
```
Sidebar: game clicked
  → game_selected signal
  → main_window._on_game_selected()
    → Load hero/logo art
    → get_sync_state()
    → Update status indicator
    → If BACKUP_AHEAD: auto-restore
    → If LOCAL_AHEAD: auto-backup
```

### On Game Launch:
```
GameDetail: Play button clicked
  → play_requested signal
  → main_window._on_play_game()
    → set_needs_backup() [create dirty flag]
    → Wait for Nextcloud sync
    → process_manager.launch_game()
    → [Game runs]
    → game_stopped signal
    → Run auto-backup
    → clear_needs_backup() [remove dirty flag]
```

---

## Sync States Explained

| State | Meaning | Action |
|-------|---------|--------|
| `NO_BACKUP` | No backup exists for this game | None |
| `SYNCED` | Local = Backup | None |
| `LOCAL_AHEAD` | Dirty flag exists (game was played) | Auto-backup |
| `BACKUP_AHEAD` | Other machine's session is newer | Auto-restore |
| `CONFLICT` | Both machines have changes | Show dialog |

---

## Files You Can Ignore

These are stable and rarely need changes:

- `core/models.py` - Just dataclasses
- `core/sources.py` - Just color definitions
- `core/database.py` - Just SQL queries
- `ui/themes.py` - Just CSS
- Everything in `scrapers/` - Only run manually

---

## Next Steps

1. **Read this document** - Does it make sense?
2. **Decide on refactoring** - Do you want the controller split?
3. **Prioritize** - What's most confusing right now?

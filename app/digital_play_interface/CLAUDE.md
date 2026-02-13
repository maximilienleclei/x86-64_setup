# video_game_interface

## Maintaining This Documentation

IMPORTANT! Update this file whenever:
- New files or directories are added/removed
- Directory structure changes
- Files are moved or renamed

---

## Codebase Tree

```
video_game_interface/
├── art/
│   ├── data/                            # Cached artwork files (hashed filenames)
│   └── utils.py                         # Fetches and caches artwork from SteamGridDB
├── library/                             # Game database and ranking aggregation
│   ├── fetch/                           # Ranking scrapers (8+ sources) and JSON output
│   │   ├── backloggd_avg_rating.py
│   │   ├── backloggd_avg_rating.json
│   │   └── ...
│   ├── merge/                           # Ranked + custom games merging
│   │   ├── additional_collections.json  # Manual additions outside scrapers
│   │   ├── fix.json                     # Title aliases and corrections
│   │   └── library.json                 # Database
│   ├── fetch.py                         # Orchestrates all ranking scrapers
│   ├── merge.py                         # Combines rankings and deduplicates games
│   └── registry.py                      # Game/ranking models with cached lookup
├── links/                               # Per-game external links management
│   ├── utils.py
│   └── links.json                       # Database
├── play/                                # Game launching and process management
│   ├── config.py                        # Launch config for Steam/Proton/custom (supports UMU_ID bypass)
│   ├── process.py                       # Subprocess execution and monitoring
│   ├── monitor.py                       # Gamepad kill combo detection (L3+R3+L2+R2)
│   ├── launch_common.json               # Shared launch configs (drives h, i, j)
│   └── launch_desktop.json              # Local launch configs (this machine only)
├── saves/                               # Save backup/restore and cross-machine sync
│   ├── ludusavi.py                      # Ludusavi CLI wrapper
│   ├── nextcloud.py                     # Nextcloud cloud sync
│   ├── sessions.py                      # Save conflict detection
│   └── sessions_test.py
├── ui/                                  # PyQt6 interface
│   ├── widgets/                         # UI components and dialogs
│   │   ├── dialog/
│   │   │   ├── art_picker.py            # Select artwork for game
│   │   │   ├── sync_conflict.py         # Resolve save sync conflicts
│   │   │   ├── links.py                 # Add/edit custom game links (wiki, guides, etc.)
│   │   │   └── launch_settings.py       # Configure per-game launch settings
│   │   ├── sidebar.py                   # Game list (searchable, filterable)
│   │   ├── detail.py                    # Game detail and launch panel
│   │   ├── hero.py                      # Large game artwork display
│   │   ├── links.py                     # External links widget
│   │   ├── rank_table.py                # Ranking table display
│   │   ├── ludusavi_status.py           # Save sync status indicator
│   │   ├── nextcloud_status.py          # Cloud sync status
│   │   └── legend.py                    # Info legend (rankings explanation)
│   ├── interface/                       # Qt service layer (signals/slots)
│   │   ├── art.py                       # Async artwork fetching with caching
│   │   ├── play.py                      # Game launching with lifecycle signals
│   │   └── saves.py                     # Async backup/restore operations
│   ├── input/                           # Controller and keyboard input
│   │   ├── gamepad.py                   # SDL2 gamepad mapping and evdev monitoring
│   │   └── navigation.py                # Focus/navigation state machine
│   ├── app.py                           # QApplication initialization
│   ├── window.py                        # MainWindow coordinator
│   └── theme.py                         # Stylesheet
├── venv/
├── main.py
└── run.sh                               # Launcher (exits/starts on game start/exit)
```

---

### Key Proton commands
- Always use `waitforexitandrun` (not `run`) to trigger protonfixes
- Always pass `SteamAppId=APPID SteamGameId=APPID`
- In launch config: `"skip_steam_wrapper": true` adds UMU_ID automatically

### Launch config location
- Drives h, i, j → `play/launch_common.json` (shared)
- Other drives → `play/launch_desktop.json` (local)


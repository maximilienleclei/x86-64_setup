# Save Sync Feature - Test Cases

## Context for New Sessions

This document describes testing for the **cross-machine save game sync** feature in the game launcher. The feature uses:

1. **Ludusavi** - CLI tool for backing up/restoring game saves
2. **Session tracking** - JSON files that track which machine has the latest backup
3. **Dirty flag files** - `needs_backup_<hostname>.flag` marks games that were played but not yet backed up
4. **Nextcloud** - Syncs the backup folder between machines

### How It Works

**On game launch:**
1. Create `needs_backup_<hostname>.flag` in the game's backup folder
2. Wait for Nextcloud to sync the flag (up to 5s, or proceed if offline)
3. Launch the game

**On game exit (if auto-backup enabled):**
1. Run Ludusavi backup
2. Create session snapshot
3. Delete the `needs_backup` flag

**On launcher startup / manual Sync button:**
1. Scan all games with backups
2. Categorize by sync state:
   - **LOCAL_AHEAD** (flag exists) → Auto-backup
   - **BACKUP_AHEAD** (other machine's session is newer) → Auto-restore
   - **CONFLICT** (diverged branches) → Show dialog
   - **SYNCED** → No action needed
3. Process each category

**When selecting a game:**
- Check `get_sync_state()` which includes the dirty flag check
- Show appropriate status indicator
- Trigger auto-backup or auto-restore as needed

### Key Changes from Previous Version

- **LOCAL_AHEAD is back** - Now detected via dirty flag file, not `ludusavi backup --preview`
- **Startup sync** - Backs up LOCAL_AHEAD games AND restores BACKUP_AHEAD games
- **Sync button** - Manual trigger for the sync flow
- **Nextcloud sync wait** - Waits for flag to sync before game launch
- **Gamescope support** - Auto-starts/stops Nextcloud when not in KDE

---

## Setup
- Test game: The Witcher 3: Wild Hunt
- Backup path: `~/Nextcloud/video_games/backups/The Witcher 3_ Wild Hunt/`
- Run with: `./launcher-loop.sh`

---

## Test 1: No Backup Exists
**Setup:**
```bash
rm -rf ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt/*
```
**Expected:** Shows "No backup" (grey)

---

## Test 2: Synced State
**Setup:**
```bash
cd ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt
rm -f current_*.json history_*.json needs_backup_*.flag && rm -rf sessions/*
SESSION="session-$(date +%s)"
mkdir -p "sessions/$SESSION"
echo "{\"current_session_id\": \"$SESSION\", \"last_synced_session_id\": null}" > current_desktop.json
cat > history_desktop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$SESSION": {"session_id": "$SESSION", "parent_session_id": null, "machine_id": "desktop", "machine_name": "desktop", "timestamp": "$(date -Iseconds)", "is_synced": true}}, "archived_branches": []}
EOF
```
**Expected:** Shows "Synced" (green)

---

## Test 3: Backup Ahead (Auto-Restore)
**Setup:**
```bash
cd ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt
rm -f current_*.json history_*.json needs_backup_*.flag && rm -rf sessions/*
DESKTOP="desktop-$(date +%s)"
LAPTOP="laptop-$(date +%s)"
mkdir -p "sessions/$DESKTOP" "sessions/$LAPTOP"

echo "{\"current_session_id\": \"$DESKTOP\", \"last_synced_session_id\": null}" > current_desktop.json
echo "{\"current_session_id\": \"$LAPTOP\", \"last_synced_session_id\": \"$DESKTOP\"}" > current_laptop.json

cat > history_desktop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$DESKTOP": {"session_id": "$DESKTOP", "parent_session_id": null, "machine_id": "d", "machine_name": "desktop", "timestamp": "$(date -Iseconds -d '1 hour ago')", "is_synced": true}}, "archived_branches": []}
EOF

cat > history_laptop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$LAPTOP": {"session_id": "$LAPTOP", "parent_session_id": "$DESKTOP", "machine_id": "l", "machine_name": "laptop", "timestamp": "$(date -Iseconds)", "is_synced": true}}, "archived_branches": []}
EOF
```
**Expected:**
1. "Backup newer" (orange-yellow) for ~1.5s
2. "Restoring..." (purple, pulsing)
3. "Synced" (green)

---

## Test 4: Local Ahead (Auto-Backup via Dirty Flag)
**Setup:**
```bash
cd ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt
rm -f current_*.json history_*.json needs_backup_*.flag && rm -rf sessions/*
SESSION="session-$(date +%s)"
mkdir -p "sessions/$SESSION"
echo "{\"current_session_id\": \"$SESSION\", \"last_synced_session_id\": null}" > current_desktop.json
cat > history_desktop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$SESSION": {"session_id": "$SESSION", "parent_session_id": null, "machine_id": "desktop", "machine_name": "desktop", "timestamp": "$(date -Iseconds)", "is_synced": true}}, "archived_branches": []}
EOF
# Create the dirty flag - simulates game was played but not backed up
touch needs_backup_desktop.flag
```
**Expected:**
1. "Local newer" (yellow-green) briefly
2. "Backing up..." (light blue, pulsing)
3. "Synced" (green)
4. Flag file should be deleted after backup

---

## Test 5: Conflict (Local Played + Backup Ahead)
**Setup:**
```bash
cd ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt
rm -f current_*.json history_*.json needs_backup_*.flag && rm -rf sessions/*
DESKTOP="desktop-$(date +%s)"
LAPTOP="laptop-$(date +%s)"
mkdir -p "sessions/$DESKTOP" "sessions/$LAPTOP"

echo "{\"current_session_id\": \"$DESKTOP\", \"last_synced_session_id\": null}" > current_desktop.json
echo "{\"current_session_id\": \"$LAPTOP\", \"last_synced_session_id\": \"$DESKTOP\"}" > current_laptop.json

cat > history_desktop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$DESKTOP": {"session_id": "$DESKTOP", "parent_session_id": null, "machine_id": "d", "machine_name": "desktop", "timestamp": "$(date -Iseconds -d '1 hour ago')", "is_synced": true}}, "archived_branches": []}
EOF

cat > history_laptop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$LAPTOP": {"session_id": "$LAPTOP", "parent_session_id": "$DESKTOP", "machine_id": "l", "machine_name": "laptop", "timestamp": "$(date -Iseconds)", "is_synced": true}}, "archived_branches": []}
EOF

# Create the dirty flag - local was played while backup is also ahead = CONFLICT
touch needs_backup_desktop.flag
```
**Expected:**
1. "Conflict!" (orange)
2. Click indicator → Dialog appears
3. Choose option → Resolves to "Synced"

---

## Test 6: Session Conflict (Diverged Branches)
**Setup:**
```bash
cd ~/Nextcloud/video_games/backups/The\ Witcher\ 3_\ Wild\ Hunt
rm -f current_*.json history_*.json needs_backup_*.flag && rm -rf sessions/*
PARENT="parent-$(date +%s)"
DESKTOP="desktop-$(date +%s)"
LAPTOP="laptop-$(date +%s)"
mkdir -p "sessions/$PARENT" "sessions/$DESKTOP" "sessions/$LAPTOP"

echo "{\"current_session_id\": \"$DESKTOP\", \"last_synced_session_id\": \"$PARENT\"}" > current_desktop.json
echo "{\"current_session_id\": \"$LAPTOP\", \"last_synced_session_id\": \"$PARENT\"}" > current_laptop.json

cat > history_desktop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$PARENT": {"session_id": "$PARENT", "parent_session_id": null, "machine_id": "shared", "machine_name": "shared", "timestamp": "$(date -Iseconds -d '2 hours ago')", "is_synced": true}, "$DESKTOP": {"session_id": "$DESKTOP", "parent_session_id": "$PARENT", "machine_id": "d", "machine_name": "desktop", "timestamp": "$(date -Iseconds -d '1 hour ago')", "is_synced": true}}, "archived_branches": []}
EOF

cat > history_laptop.json << EOF
{"game_title": "The Witcher 3: Wild Hunt", "sessions": {"$LAPTOP": {"session_id": "$LAPTOP", "parent_session_id": "$PARENT", "machine_id": "l", "machine_name": "laptop", "timestamp": "$(date -Iseconds)", "is_synced": true}}, "archived_branches": []}
EOF
```
**Expected:**
1. "Conflict!" (orange)
2. Click → Dialog shows both options with timestamps
3. Choose one → Resolves to "Synced"

---

## Test 7: Manual Sync Button
**Setup:** Same as Test 4 (LOCAL_AHEAD state with dirty flag)
**Steps:** Click the "Sync" button in the sidebar

**Expected:**
1. Log shows "Manual sync requested"
2. Log shows "Startup sync: 1 to backup, 0 to restore, 0 conflicts"
3. Backup runs, flag is cleared
4. Status shows "Synced"

---

## Test 8: Startup Sync with Multiple Games
**Setup:** Set up multiple games with different states:
- Game A: LOCAL_AHEAD (dirty flag)
- Game B: BACKUP_AHEAD (laptop session newer)
- Game C: CONFLICT

**Expected on startup:**
1. Log shows correct counts for each category
2. LOCAL_AHEAD games get backed up
3. BACKUP_AHEAD games get restored
4. CONFLICT games show dialogs

---

## Test 9: Game Launch Creates Flag
**Setup:** Start with a SYNCED state (Test 2)
**Steps:** Click "Play" button on a configured game

**Expected:**
1. Flag file `needs_backup_desktop.flag` is created
2. Brief wait for Nextcloud sync (check logs for "Nextcloud synced" or "timeout")
3. Game launches

---

## Test 10: Game Exit Clears Flag
**Setup:** Launch a game (creates flag), then exit
**Steps:** Wait for game to exit

**Expected:**
1. Auto-backup runs
2. Flag file is deleted
3. Status shows "Synced"

---

## Status Indicator Colors & Labels

| State | Label | Color | Pulsing |
|-------|-------|-------|---------|
| NO_BACKUP | "No backup" | Grey (#9E9E9E) | No |
| SYNCED | "Synced" | Green (#4CAF50) | No |
| BACKUP_NEWER | "Backup newer" | Orange-yellow (#FFB347) | No |
| LOCAL_NEWER | "Local newer" | Yellow-green (#bfff1b) | No |
| CONFLICT | "Conflict!" | Orange (#FF9800) | No |
| BACKING_UP | "Backing up..." | Light blue (#90CAF9) | Yes |
| RESTORING | "Restoring..." | Purple (#7B1FA2) | Yes |
| FAILED | "Failed" | Red (#F44336) | No |

---

## Files Modified in This Feature

- `launcher/core/save_sessions.py`:
  - Re-added `LOCAL_AHEAD` to `SyncState` enum
  - Added `set_needs_backup()`, `needs_backup()`, `clear_needs_backup()` methods
  - Updated `get_sync_state()` to check dirty flag
- `launcher/core/ludusavi.py`:
  - Added `stdin=subprocess.DEVNULL` to prevent hanging
- `launcher/ui/desktop/main_window.py`:
  - Simplified status check (removed async local changes check)
  - Added Nextcloud sync wait before game launch
  - Added gamescope Nextcloud start/stop
  - Updated startup sync to handle LOCAL_AHEAD
  - Connected Sync button signal
- `launcher/ui/widgets/sidebar.py`:
  - Added Sync button
  - Added `sync_requested` signal

---

## Decision Matrix

| Dirty Flag? | Backup Ahead? | Result |
|-------------|---------------|--------|
| No | No | SYNCED |
| No | Yes | BACKUP_AHEAD (restore) |
| Yes | No | LOCAL_AHEAD (backup) |
| Yes | Yes | CONFLICT (user resolves) |

---

## Architecture Reference

### Key Files

| File | Purpose |
|------|---------|
| `launcher/core/save_sessions.py` | Session tracking: `SessionManager`, `SyncState`, `get_sync_state()`, dirty flag methods |
| `launcher/core/ludusavi.py` | Ludusavi CLI wrapper: `LudusaviManager` |
| `launcher/ui/desktop/main_window.py` | Main UI: `_update_ludusavi_status_for_game()`, `run_startup_restore()`, `_on_manual_sync()` |
| `launcher/ui/widgets/sidebar.py` | Sidebar with Sync button |
| `launcher/ui/widgets/ludusavi_status.py` | Status indicator widget |
| `launcher/ui/widgets/save_conflict_dialog.py` | Conflict resolution dialog |

### Session File Structure

Stored in `~/Nextcloud/video_games/backups/<Game Name>/`:

```
├── current_<hostname>.json      # Each machine's current session pointer
├── history_<hostname>.json      # Each machine's session history
├── needs_backup_<hostname>.flag # Dirty flag (game played, not yet backed up)
└── sessions/
    └── <session_id>/            # Actual backup files for each session
```

### SyncState Enum

```python
class SyncState(Enum):
    NO_BACKUP = auto()    # No backup exists
    SYNCED = auto()       # Local and backup are in sync
    LOCAL_AHEAD = auto()  # Local has unsaved changes (needs backup)
    BACKUP_AHEAD = auto() # Backup is ahead (needs restore)
    CONFLICT = auto()     # Divergence or local+backup both ahead
```

### Gamescope Detection

- Checks `KDE_SESSION_VERSION` environment variable
- If NOT set → gamescope mode → start/stop Nextcloud with launcher
- If set → KDE mode → Nextcloud managed externally

"""Where things live on this setup (the same on every host): THE place to look
up or change a folder outside the repo.

Modules import what they need from here. Files inside the repo are located by
the module that owns them (e.g. play/config.py: play/launch.json).
"""

from pathlib import Path

HOME = Path.home()

DROPBOX_ROOT = HOME / "cloud/Proton Drive"     # The Dropbox folder ("/" in the Dropbox web API)

# --- The play/digital folder in Dropbox (this repo is a subfolder of it) ---
DIGITAL = DROPBOX_ROOT / "consume/play/digital"
GAMES_FILE = DIGITAL / "games.tsv"         # THE game list (library/registry.py)
RETROARCH_SAVES = DIGITAL / "self/RetroArch"  # Live emulator saves and states, synced by Dropbox
SAVE_BACKUPS = DIGITAL / "self/Ludusavi"   # Save backups + their sessions (save/)
DROPBOX_CONTENT = DIGITAL / "content"      # Platform folders of small games/ROMs (play/scan.py)

# --- Games on local drives (play/scan.py lists the drives themselves) ---
MNT = HOME / "mnt"                          # Where the other drives are mounted
GAME_STORAGE = HOME / "local/storage"       # Where Setup's file dialog starts

# --- Proton, run directly (no Steam client): everything of it in one folder ---
PROTON = HOME / "app/Proton"
PROTON_VERSIONS = PROTON / "version"        # One folder per Proton build, each with a `proton` executable
PROTON_PREFIXES = PROTON / "prefix"         # One Proton prefix per game, named after it (Game.title)
PROTON_DIRS = [PROTON_VERSIONS]             # Folders holding Proton versions

# --- Steam: installed natively, or sandboxed with its HOME remapped ---
# steamcmd's home (its own files, cached logins, app info): in ~/app, kept across reboots
# (its default, ~/.steam, is on the system image, rebuilt at every boot: logins forgotten)
STEAMCMD_HOME = HOME / "app/steamcmd"
STEAM_SANDBOX_HOME = HOME / "app/Steam"         # x86-64_setup's Steam sandbox (app/Steam.sh) keeps its home here
STEAM_SANDBOXED = STEAM_SANDBOX_HOME / ".local/share/Steam"

# Ludusavi's list of games (where they save, how they launch), kept up to date by Ludusavi
LUDUSAVI_MANIFEST = HOME / ".config/ludusavi/manifest.yaml"

# --- This interface's own files outside the repo ---
CACHE_DIR = HOME / ".cache/digital_play_interface"
STEAM_ACCOUNT_NOTICES = CACHE_DIR / "steam_account_notices.json"  # play/online.py: a game's own-account notice on Steam's store
# What has to outlive a reboot (/tmp doesn't): the game being played, the last one shown
STATE_DIR = HOME / ".local/state/digital_play_interface"
LOG_DIR = STATE_DIR / "logs"  # log_files.py: the interface's log by day, each game's last run

# --- The interface's own data: personal, so gitignored (the repository is public); synced by Dropbox ---
# The main checkout's data/ (absolute path: a worktree uses the same data)
INTERFACE_DATA = HOME / "cloud/Proton Drive/produce/x86-64_setup/app/digital_play_interface/data"
LAUNCH_CONFIGS = INTERFACE_DATA / "launch.json"            # Every game's launch config (play/config.py)
INCOMPATIBLE_GAMES = INTERFACE_DATA / "incompatible.json"  # Games that can't run on Linux
ART_DIR = INTERFACE_DATA / "art"                           # Cached artwork (art/util.py)
ART_ALIASES = INTERFACE_DATA / "art_alias.json"            # Title aliases for art lookup
LOGO_POSITIONS = INTERFACE_DATA / "logo_position.json"     # Logo placement per game
EXE_GUESS_SKIP_DIRS = INTERFACE_DATA / "exe_guess_skip_dirs.txt"  # More folders play/exe_guess.py skips, one per line
ONLINE_GAMES = INTERFACE_DATA / "online.json"              # Games played online (play/online.py): the rest offline
HOOKS_DIR = INTERFACE_DATA / "hooks"                       # Optional personal hooks (play/hooks.py)
STEAMWORKS_FILES = INTERFACE_DATA / "steamworks_files.txt"  # File names of Steam's API in a game (play/online.py)
# SteamGridDB API key (art/util.py), the key alone
STEAMGRIDDB_KEY_FILE = INTERFACE_DATA / "steamgriddb_key"
# Dropbox web API credentials (play/storage.py: the account's space, for the storage panel): the
# access token alone, or JSON {"app_key", "app_secret", "refresh_token"} (never expires); made by dev/dropbox_auth.py
DROPBOX_TOKEN_FILE = INTERFACE_DATA / "dropbox_token"

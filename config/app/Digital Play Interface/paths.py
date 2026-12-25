"""Where things live on this setup (the same on every host): THE place to look
up or change a folder outside the repo.

Modules import what they need from here. Files inside the repo are located by
the module that owns them (e.g. play/config.py: play/launch.json).
"""

import os
from pathlib import Path

HOME = Path.home()

# Proton Drive's folder, synced both ways (save/proton_drive.py): the home, of which only its
# consume, exist and produce sync (x86-64_setup's config/base.toml). On a machine still on the
# layout before (~/cloud/Proton Drive), that one: this interface runs straight from the synced
# checkout, which reaches every machine before its rebuild changes the layout.
_FORMER_CLOUD_ROOT = HOME / "cloud/Proton Drive"
CLOUD_ROOT = _FORMER_CLOUD_ROOT if (_FORMER_CLOUD_ROOT / "consume").is_dir() else HOME
# The layout of today: the game library is in the home (one Home row for it: play/storage.py), and a
# game a machine adds to it stays there, never uploaded (x86-64_setup's proton_drive_frozen)
HOME_IS_PROTON_DRIVE = CLOUD_ROOT == HOME
QBITTORRENT_MOVES = HOME / "app/qBittorrent/moves"  # play/qbittorrent.py: a note per moved game, for this machine's qBittorrent
# Each machine's qBittorrent keeps its torrents (<hash>.torrent and <hash>.fastresume) in <this>/<host>, in Proton
# Drive (x86-64_setup's config/app/qBittorrent/qBittorrent.sh): a download here ports another machine's (play/qbittorrent.py)
QBITTORRENT_STATE = CLOUD_ROOT / "consume/app/qBittorrent"
QBITTORRENT_LAUNCHER = "/usr/local/bin/x86-64-setup-qbittorrent"  # Its sandboxed launcher (x86-64_setup)
# Its web interface's password, new at each start (x86-64_setup's forwarded_port.py writes it)
QBITTORRENT_PASSWORD = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "x86-64-setup-qbittorrent"

# --- The play/digital folder in Proton Drive (this repo is a subfolder of it) ---
DIGITAL = CLOUD_ROOT / "consume/play/digital"
RETROARCH_SAVES = DIGITAL / "app/RetroArch"  # Live emulator saves, synced by Proton Drive
# Each Android device's RetroArch playlists (play/android_playlists.py), in that folder: Syncthing sends them
ANDROID_PLAYLISTS = RETROARCH_SAVES / "device_playlists"
# RetroArch's CRT preset (x86-64_setup's config/app/RetroArch/shared/global.slangp, its PCs' shared config):
# vkSlang runs it over the CRT games too (play/crt.py)
CRT_PRESET = RETROARCH_SAVES / "config/global.slangp"
SAVE_BACKUPS = DIGITAL / "app/Ludusavi"     # Save backups + their sessions (save/)
CLOUD_CONTENT = DIGITAL / "content"      # Platform folders of small games/ROMs (play/scan.py)

# --- Games on local drives (play/scan.py lists the drives themselves) ---
MNT = HOME / "mnt"                          # Where the other drives are mounted
GAME_STORAGE = HOME / "local/storage"       # Where Setup's file dialog starts

# --- Proton, run directly (no Steam client): everything of it in one folder ---
PROTON = HOME / "app/Proton"
PROTON_VERSIONS = PROTON / "version"        # One folder per Proton build, each with a `proton` executable
PROTON_PREFIXES = PROTON / "prefix"         # One Proton prefix per game, named after it (Game.title)
PLAYER_SUGGESTIONS = PROTON / "player_suggestions.json"  # play/player_suggestions.py: boiled down from ProtonDB
PROTON_GAMES = PROTON / "games.json"        # Which build each game plays with, which worked (play/proton.py)
# A Steam game's Steam home, if it has one: <app id>/, laid out as Steam's (.steam/sdk64/steamclient.so,
# .local/share/Steam), whose Steam client it gets offline (play/config.py; made by whatever sets one up)
STEAM_HOMES = PROTON / "steam-home"

# --- Steam: installed natively, or sandboxed with its HOME remapped ---
# steamcmd's home (its own files, cached logins, app info): in ~/app, kept across reboots
# (its default, ~/.steam, is on the system image, rebuilt at every boot: logins forgotten)
STEAMCMD_HOME = HOME / "app/SteamCMD"
STEAM_SANDBOX_HOME = HOME / "app/Steam"         # x86-64_setup's Steam sandbox (config/app/Steam/Steam.sh) keeps its home here
STEAM_SANDBOXED = STEAM_SANDBOX_HOME / ".local/share/Steam"

# Ludusavi's list of games (where they save, how they launch), kept up to date by Ludusavi
LUDUSAVI_MANIFEST = HOME / ".config/ludusavi/manifest.yaml"

# --- This interface's own files outside the repo ---
CACHE_DIR = HOME / ".cache/digital_play_interface"
STEAM_ACCOUNT_NOTICES = CACHE_DIR / "steam_account_notices.json"  # play/online.py: a game's own-account notice on Steam's store
# What has to outlive a reboot (/tmp doesn't, nor ~/.local/state: x86-64_setup rebuilds the home at each boot,
# ~/app is kept): the game being played, the last one shown, the logs. Beside its venv (run.sh)
STATE_DIR = HOME / "app/Digital Play Interface/state"
# This machine's selection in Proton Drive, one path a line (x86-64_setup's config/app/Proton Drive/
# proton_drive_ready.py, its CHOSEN): the games kept here are added and removed in it, as Proton Drive's
# Choose files does with what it ticks. Each machine has its own (not synced).
PROTON_DRIVE_CHOSEN = HOME / "app/Proton Drive/selection"
# The sizes of this machine's games as last measured (play/devices.py), its own only: beside its venv
# (run.sh), as ~/app outlives a reboot; never synced nor read by another machine
GAME_SIZES = STATE_DIR.parent / "game_sizes.json"
# The copies the steam-updates service brought to a request's build (play/steam_catchup.py): this machine's own, never synced
STEAM_UPDATES_DONE = STATE_DIR.parent / "steam_updates_done.json"
LOG_DIR = STATE_DIR / "logs"  # log_files.py: the interface's log by day, each game's last run

# The process ID of the game running now (play/launch.py start()), for the
# screens' display profile (x86-64_setup's config/home/.local/bin/screen-profile,
# which names the same file): HDR, wide color and VRR while a game runs. A game
# that ended leaves its file behind, with the ID of a process gone.
RUNNING_GAME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "digital-play-interface-game.pid"

# THE game list (library/registry.py), public like the code: this checkout's own
GAMES_FILE = Path(__file__).parent / "library/games.tsv"
# The games of it drawn for a CRT, with the resolution they draw at (play/crt.py), public too
CRT_FILE = Path(__file__).parent / "library/crt.tsv"
STEAM_NAMES = Path(__file__).parent / "library/steam_names.tsv"  # Games Steam sells under another name (play/steam_id.py)

# --- The interface's own data: personal, so gitignored (the repository is public); synced by Proton Drive ---
# The main checkout's data/ (absolute path: a worktree uses the same data)
INTERFACE_DATA = CLOUD_ROOT / "produce/x86-64_setup/config/app/Digital Play Interface/data"
# Where each game of games.tsv comes from (library/registry.py): Game, Date, Source
SOURCES_FILE = INTERFACE_DATA / "sources.tsv"
# The Android devices' repository: each one's include list of the library (library/<device>.stignore)
ANDROID_SETUP = CLOUD_ROOT / "produce/AArch64_setup"
LAUNCH_CONFIGS = INTERFACE_DATA / "launch.json"            # Every game's launch config (play/config.py)
INCOMPATIBLE_GAMES = INTERFACE_DATA / "incompatible.json"  # Games that can't run on Linux
SCALED_GAMES = INTERFACE_DATA / "scaled.json"             # Games that stay smaller than the screen: their size (play/scaled.py)
ART_DIR = INTERFACE_DATA / "art"                           # Cached artwork (art/util.py)
PLATFORM_LOGOS = INTERFACE_DATA / "platform_logos"         # A platform's logo (<platform>.svg; ui/widget/filter_bar.py)
BRAND_LOGOS = INTERFACE_DATA / "brand_logos"               # A company's logo on a button (<name>.svg; ui/widget/detail.py)
ART_ALIASES = INTERFACE_DATA / "art_alias.json"            # Title aliases for art lookup
LOGO_POSITIONS = INTERFACE_DATA / "logo_position.json"     # Logo placement per game
# Torrents downloaded together (play/qbittorrent.py): [[infohash, ...], ...] (the MAME ROMs and CHDs)
TORRENT_GROUPS = INTERFACE_DATA / "torrent_groups.json"
EXE_GUESS_SKIP_DIRS = INTERFACE_DATA / "exe_guess_skip_dirs.txt"  # More folders play/exe_guess.py skips, one per line
ONLINE_GAMES = INTERFACE_DATA / "online.json"              # Games played online (play/online.py): the rest offline
# Sizes of the games Download could get (play/size_sweep.py), found once and kept for good: here, as
# data/ outlives a reboot and is the same on every machine (Proton Drive syncs it)
PROTON_SIZES = INTERFACE_DATA / "proton_sizes.json"
STEAM_SIZES = INTERFACE_DATA / "steam_installed_sizes.json"  # (Its owned depots only: steam_sizes.json counted them all)
STEAM_BUILDS = INTERFACE_DATA / "steam_builds.json"  # Steam games' current versions, with when asked (play/steam_updates.py)
STEAM_LAUNCHES = INTERFACE_DATA / "steam_launch.json"  # How Steam starts each Steam game (play/steam_launch.py)
# A Steam game's Update, for every machine: its build each copy is brought to, wherever it is, by each machine's own
# x86-64-setup-steam-updates service (play/steam_catchup.py), the interface open or not. One file a game, beside the rest
# of data/ (Proton Drive takes it to every machine): steam_update.<app id>.json
STEAM_UPDATE_REQUESTS = INTERFACE_DATA
TORRENT_SIZES = INTERFACE_DATA / "torrent_sizes.json"  # What a torrent's Download gets (play/qbittorrent.py), by infohash
HOOKS_DIR = INTERFACE_DATA / "hooks"                       # Optional personal hooks (play/hooks.py)
STEAMWORKS_FILES = INTERFACE_DATA / "steamworks_files.txt"  # File names of Steam's API in a game (play/online.py)
# SteamGridDB API key (art/util.py), the key alone
# The SteamGridDB API key, with the setup's other keys (gitignored, synced by Proton Drive)
STEAMGRIDDB_KEY_FILE = CLOUD_ROOT / "produce/x86-64_setup/private/secrets/steamgriddb_key"

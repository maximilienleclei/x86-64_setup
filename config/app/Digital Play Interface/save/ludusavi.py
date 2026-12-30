"""Ludusavi CLI wrapper for save game backup/restore."""

import json
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("save.ludusavi")

import yaml

LUDUSAVI_CONFIG_PATH = Path.home() / ".config" / "ludusavi" / "config.yaml"


@dataclass
class OperationResult:
    success: bool
    games_processed: int = 0
    games_total: int = 0
    error_message: str | None = None
    processed_games: list[str] | None = None


def is_available() -> bool:
    """Check if ludusavi is installed (on the PATH).

    Called for every game shown, from the UI thread: nothing is run (running
    `ludusavi --version` takes 20 ms or more each time).
    """
    return shutil.which("ludusavi") is not None


def _run(args: list[str]) -> subprocess.CompletedProcess:
    """Run ludusavi. Always returns a result: if it timed out or couldn't be
    started at all, a failed one (returncode 1, the reason in stderr), so callers
    report a failure instead of crashing their worker thread."""
    command = ["ludusavi"] + args
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        log.warning("Ludusavi command timed out: %s", " ".join(command))
        return subprocess.CompletedProcess(command, 1, "", "Ludusavi timed out")
    except OSError as e:
        log.warning("Ludusavi couldn't be run: %s", e)
        return subprocess.CompletedProcess(command, 1, "", f"Ludusavi couldn't be run: {e}")


def _parse_response(output: str) -> dict | None:
    if not output:
        return None
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        return None


def find_name(title: str, steam_id: int | None = None, name: str | None = None) -> str:
    """Ludusavi's own name for a game: it matches names exactly ("12 Orbits",
    not our "12 orbits"). Looked up by Steam ID (exact), else by name with case
    and punctuation ignored (the games.tsv name, then the title); title itself
    if nothing matches. Runs ludusavi: not on the UI thread."""
    lookups = []
    if steam_id:
        lookups.append(["--steam-id", str(steam_id)])
    for candidate in dict.fromkeys(n for n in (name, title) if n):
        lookups.append(["--normalized", candidate])
    for lookup in lookups:
        response = _parse_response(_run(["find", "--api", *lookup]).stdout) or {}
        games = response.get("games") or {}
        if games:
            return max(games, key=lambda g: games[g].get("score") or 0)
    return title


def _ludusavi_sanitize(name: str) -> str:
    """Approximate ludusavi's directory name sanitization."""
    for char in ['/', '\\', '?', '*', '"', '<', '>', '|', ':']:
        name = name.replace(char, '_')
    return name


def backup_game(game_title: str, backup_base_path: Path | None = None, force: bool = True,
                ludusavi_name: str | None = None) -> OperationResult:
    """Backup saves for a specific game (ludusavi_name: its name in Ludusavi, find_name()).

    If backup_base_path is provided, renames the ludusavi-created directory
    to match sanitize_game_title(game_title) when ludusavi uses a different
    canonical name.
    """
    args = ["backup", "--api"]
    if force:
        args.append("--force")
    args.append(ludusavi_name or game_title)

    result = _run(args)
    if result.returncode != 0:
        return OperationResult(success=False, error_message=result.stderr or "Backup failed")

    response = _parse_response(result.stdout)
    if not response:
        return OperationResult(success=True, games_processed=1, games_total=1)

    processed = response.get("overall", {}).get("processedGames", 0)

    # Ludusavi sanitizes directory names (e.g. ':' -> '_') but we want
    # the display_title as the folder name. Move contents from ludusavi's
    # directory into the expected one, then remove ludusavi's.
    if backup_base_path and processed > 0:
        expected_path = backup_base_path / sanitize_game_title(game_title)
        for ludusavi_name in response.get("games", {}):
            candidate = backup_base_path / _ludusavi_sanitize(ludusavi_name)
            if candidate.exists() and candidate != expected_path:
                expected_path.mkdir(parents=True, exist_ok=True)
                for item in candidate.iterdir():
                    dest = expected_path / item.name
                    if dest.exists():
                        if dest.is_dir():
                            shutil.rmtree(dest)
                        else:
                            dest.unlink()
                    item.rename(dest)
                candidate.rmdir()
                break

    return OperationResult(
        success=True,
        games_processed=processed,
        games_total=processed,
        processed_games=[game_title] if processed > 0 else [],
    )


def backup_all(force: bool = True) -> OperationResult:
    """Backup saves for all games."""
    args = ["backup", "--api"]
    if force:
        args.append("--force")

    result = _run(args)
    if result.returncode != 0:
        return OperationResult(success=False, error_message=result.stderr or "Backup failed")

    response = _parse_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    games = response.get("games", {})
    return OperationResult(
        success=True,
        games_processed=overall.get("processedGames", 0),
        games_total=overall.get("totalGames", 0),
        processed_games=list(games.keys()) if games else [],
    )


def restore_game(game_title: str, force: bool = True, ludusavi_name: str | None = None) -> OperationResult:
    """Restore saves for a specific game (ludusavi_name: its name in Ludusavi, find_name())."""
    args = ["restore", "--api"]
    if force:
        args.append("--force")
    args.append(ludusavi_name or game_title)

    result = _run(args)
    if result.returncode != 0:
        return OperationResult(success=False, error_message=result.stderr or "Restore failed")

    response = _parse_response(result.stdout)
    if not response:
        return OperationResult(success=True, games_processed=1, games_total=1)

    processed = response.get("overall", {}).get("processedGames", 0)
    return OperationResult(
        success=True,
        games_processed=processed,
        games_total=processed,
        processed_games=[game_title] if processed > 0 else [],
    )


def restore_all(force: bool = True, games: list[str] | None = None) -> OperationResult:
    """Restore saves for specified games or all games."""
    args = ["restore", "--api"]
    if force:
        args.append("--force")
    if games:
        args.extend(games)

    result = _run(args)
    if result.returncode != 0:
        return OperationResult(success=False, error_message=result.stderr or "Restore failed")

    response = _parse_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    games_data = response.get("games", {})
    return OperationResult(
        success=True,
        games_processed=overall.get("processedGames", 0),
        games_total=overall.get("totalGames", 0),
        processed_games=list(games_data.keys()) if games_data else [],
    )


def save_files(ludusavi_name: str) -> list[Path]:
    """The game's save files Ludusavi finds on this machine (what it would back up; a
    preview: nothing is copied)."""
    response = _parse_response(_run(["backup", "--preview", "--api", ludusavi_name]).stdout) or {}
    files = []
    for game in (response.get("games") or {}).values():
        files += [Path(path) for path in (game.get("files") or {})]
    return files


def has_local_changes(game_title: str) -> bool:
    """Check if a game has local save changes that need backup."""
    result = _run(["backup", "--preview", "--api", game_title])
    if result.returncode != 0:
        return False

    response = _parse_response(result.stdout)
    if not response:
        return False

    game_info = response.get("games", {}).get(game_title, {})
    for file_info in game_info.get("files", {}).values():
        if file_info.get("change", "").lower() in ["new", "different"]:
            return True
    return False


def find_proton_prefix_roots(prefixes_dir: Path) -> list[dict]:
    """Find all proton prefixes and return them as Ludusavi root entries."""
    roots = []
    if not prefixes_dir.exists():
        return roots

    for item in prefixes_dir.iterdir():
        if item.is_dir():
            pfx_dir = item / "pfx"
            if pfx_dir.exists() and (pfx_dir / "drive_c").exists():
                roots.append({"path": str(pfx_dir), "store": "otherWine"})
            elif (item / "drive_c").exists():
                roots.append({"path": str(item), "store": "otherWine"})
    return roots


def ensure_config(backup_path: Path, proton_prefixes_path: Path, steam_path: Path | None = None) -> bool:
    """Generate/update Ludusavi config if needed. Returns True if updated."""
    proton_roots = find_proton_prefix_roots(proton_prefixes_path)
    if steam_path and steam_path.exists():
        proton_roots.insert(0, {"path": str(steam_path), "store": "steam"})

    config = {
        "runtime": {},
        "manifest": {"enable": True},
        "language": "en-US",
        "theme": "dark",
        "roots": proton_roots,
        "backup": {
            "path": str(backup_path),
            "ignoredGames": [],
            "filter": {
                "excludeStoreScreenshots": False,
                "ignoredPaths": ["~/.config", "~/.local/share", "~/.local/state"],
            },
            "retention": {"full": 1, "differential": 0},
            "format": {"chosen": "simple"},
        },
        "restore": {
            "path": str(backup_path),
            "ignoredGames": [],
        },
        "scan": {
            "showDeselectedGames": True,
            "showUnchangedGames": True,
            "showUnscannedGames": True,
        },
        "customGames": [],
    }

    LUDUSAVI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    if LUDUSAVI_CONFIG_PATH.exists():
        try:
            existing = yaml.safe_load(LUDUSAVI_CONFIG_PATH.read_text()) or {}
            existing_backup = existing.get("backup", {}).get("path", "")
            existing_roots = {r.get("path") for r in existing.get("roots", [])}
            new_roots = {r.get("path") for r in proton_roots}

            if existing_backup == str(backup_path) and new_roots <= existing_roots:
                return False

            existing.setdefault("backup", {})["path"] = str(backup_path)
            existing.setdefault("restore", {})["path"] = str(backup_path)
            for root in proton_roots:
                if root["path"] not in existing_roots:
                    existing.setdefault("roots", []).append(root)
            config = existing
        except (yaml.YAMLError, OSError):
            pass

    backup_path.mkdir(parents=True, exist_ok=True)
    from save.backup import atomic_write
    atomic_write(LUDUSAVI_CONFIG_PATH, yaml.dump(config, default_flow_style=False, sort_keys=False))
    return True


def update_config():
    """The config for this machine's prefixes as they are now: before each Ludusavi run
    (a game played for the first time makes its prefix, which Ludusavi only searches
    once the config lists it). Reads a folder: not on the UI thread."""
    from paths import PROTON_PREFIXES, SAVE_BACKUPS, STEAM_SANDBOXED
    try:
        ensure_config(SAVE_BACKUPS, PROTON_PREFIXES, STEAM_SANDBOXED)
    except Exception as e:
        log.warning(f"Failed to ensure ludusavi config: {e}")


def sanitize_game_title(title: str) -> str:
    """Sanitize a game title for use as a folder name (Linux)."""
    return title.replace('/', '_')


@dataclass
class BackupInfo:
    game_title: str
    has_backup: bool
    backup_path: Path | None = None
    file_count: int = 0
    total_size: int = 0


def get_backup_info(game_title: str, backup_base_path: Path) -> BackupInfo:
    """Get backup status for a specific game."""
    game_backup_path = backup_base_path / sanitize_game_title(game_title)

    if not game_backup_path.exists():
        return BackupInfo(game_title=game_title, has_backup=False)

    file_count = 0
    total_size = 0
    for f in game_backup_path.rglob("*"):
        if f.is_file():
            file_count += 1
            total_size += f.stat().st_size

    return BackupInfo(
        game_title=game_title,
        has_backup=True,
        backup_path=game_backup_path,
        file_count=file_count,
        total_size=total_size,
    )

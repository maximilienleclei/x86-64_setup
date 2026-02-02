"""Ludusavi CLI subprocess wrapper."""

import json
import logging
import subprocess
from dataclasses import dataclass

log = logging.getLogger("launcher.ludusavi_cli")


@dataclass
class OperationResult:
    """Result of a backup/restore operation."""

    success: bool
    games_processed: int = 0
    games_total: int = 0
    error_message: str | None = None
    processed_games: list[str] | None = None


def run_ludusavi(args: list[str], capture_output: bool = True) -> subprocess.CompletedProcess:
    """Run a ludusavi command with the given arguments.

    Note: --api flag is added after the subcommand (backup/restore), not as a global flag.
    """
    cmd = ["ludusavi"] + args
    log.debug(f"Running: {' '.join(cmd)}")

    result = subprocess.run(
        cmd,
        capture_output=capture_output,
        text=True,
        stdin=subprocess.DEVNULL,  # Prevent hang when ludusavi tries to read stdin
    )

    return result


def parse_api_response(output: str) -> dict | None:
    """Parse JSON API response from ludusavi."""
    if not output:
        return None

    try:
        return json.loads(output)
    except json.JSONDecodeError as e:
        log.error(f"Failed to parse ludusavi output: {e}")
        return None


def backup_game(game_title: str, force: bool = True) -> OperationResult:
    """Backup saves for a specific game."""
    args = ["backup", "--api"]
    if force:
        args.append("--force")
    args.append(game_title)

    result = run_ludusavi(args)

    if result.returncode != 0:
        log.error(f"Ludusavi backup failed for {game_title}: {result.stderr}")
        return OperationResult(
            success=False,
            error_message=result.stderr or "Backup failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True, games_processed=1, games_total=1)

    overall = response.get("overall", {})
    processed = overall.get("processedGames", 0)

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

    result = run_ludusavi(args)

    if result.returncode != 0:
        log.error(f"Ludusavi backup all failed: {result.stderr}")
        return OperationResult(
            success=False,
            error_message=result.stderr or "Backup failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    processed = overall.get("processedGames", 0)
    total = overall.get("totalGames", 0)

    games = response.get("games", {})
    processed_games = list(games.keys()) if games else []

    return OperationResult(
        success=True,
        games_processed=processed,
        games_total=total,
        processed_games=processed_games,
    )


def restore_game(game_title: str, force: bool = True) -> OperationResult:
    """Restore saves for a specific game."""
    args = ["restore", "--api"]
    if force:
        args.append("--force")
    args.append(game_title)

    result = run_ludusavi(args)

    if result.returncode != 0:
        log.error(f"Ludusavi restore failed for {game_title}: {result.stderr}")
        return OperationResult(
            success=False,
            error_message=result.stderr or "Restore failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True, games_processed=1, games_total=1)

    overall = response.get("overall", {})
    processed = overall.get("processedGames", 0)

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

    result = run_ludusavi(args)

    if result.returncode != 0:
        log.error(f"Ludusavi restore all failed: {result.stderr}")
        return OperationResult(
            success=False,
            error_message=result.stderr or "Restore failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    processed = overall.get("processedGames", 0)
    total = overall.get("totalGames", 0)

    games_data = response.get("games", {})
    processed_games = list(games_data.keys()) if games_data else []

    return OperationResult(
        success=True,
        games_processed=processed,
        games_total=total,
        processed_games=processed_games,
    )


def preview_backup(game_title: str | None = None) -> OperationResult:
    """Preview what would be backed up without actually doing it."""
    args = ["backup", "--api", "--preview"]
    if game_title:
        args.append(game_title)

    result = run_ludusavi(args)

    if result.returncode != 0:
        return OperationResult(
            success=False,
            error_message=result.stderr or "Preview failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    total = overall.get("totalGames", 0)

    games = response.get("games", {})
    processed_games = list(games.keys()) if games else []

    return OperationResult(
        success=True,
        games_processed=0,
        games_total=total,
        processed_games=processed_games,
    )


def preview_restore(game_title: str | None = None) -> OperationResult:
    """Preview what would be restored without actually doing it."""
    args = ["restore", "--api", "--preview"]
    if game_title:
        args.append(game_title)

    result = run_ludusavi(args)

    if result.returncode != 0:
        return OperationResult(
            success=False,
            error_message=result.stderr or "Preview failed",
        )

    response = parse_api_response(result.stdout)
    if not response:
        return OperationResult(success=True)

    overall = response.get("overall", {})
    total = overall.get("totalGames", 0)

    games = response.get("games", {})
    processed_games = list(games.keys()) if games else []

    return OperationResult(
        success=True,
        games_processed=0,
        games_total=total,
        processed_games=processed_games,
    )


def has_local_changes(game_title: str) -> bool:
    """Check if a game has local save changes that need backup."""
    args = ["backup", "--preview", "--api", game_title]
    result = run_ludusavi(args)

    if result.returncode != 0:
        log.debug(f"Ludusavi preview failed for {game_title}: {result.stderr}")
        return False

    response = parse_api_response(result.stdout)
    if not response:
        return False

    games = response.get("games", {})
    if not games:
        return False

    game_info = games.get(game_title, {})
    files = game_info.get("files", {})

    for file_path, file_info in files.items():
        if file_info.get("change") in ["new", "different", "same"]:
            return True

    return False


def is_available() -> bool:
    """Check if ludusavi is installed and available."""
    try:
        result = subprocess.run(
            ["ludusavi", "--version"],
            capture_output=True,
            text=True,
        )
        return result.returncode == 0
    except FileNotFoundError:
        return False

"""Ludusavi save game backup/restore manager."""

import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import Config

log = logging.getLogger("launcher.ludusavi")


@dataclass
class BackupInfo:
    """Information about a game's backup status."""

    game_title: str
    has_backup: bool
    backup_path: Path | None = None
    file_count: int = 0
    total_size: int = 0  # bytes


@dataclass
class OperationResult:
    """Result of a backup/restore operation."""

    success: bool
    games_processed: int = 0
    games_total: int = 0
    error_message: str | None = None
    processed_games: list[str] | None = None


class LudusaviManager:
    """Manages Ludusavi backup/restore operations."""

    LUDUSAVI_CONFIG_PATH = Path.home() / ".config" / "ludusavi" / "config.yaml"

    def __init__(self, config: Config | None = None):
        self.config = config or Config()

    def _get_backup_path(self) -> Path:
        """Get the configured backup path."""
        return Path(self.config.ludusavi_backup_path).expanduser()

    def _get_proton_prefixes_path(self) -> Path:
        """Get the proton prefixes path."""
        return Path.home() / ".proton_prefixes"

    def _find_proton_prefix_roots(self) -> list[dict]:
        """Find all proton prefixes and return them as Ludusavi root entries.

        Proton creates prefixes with a 'pfx' subdirectory, so we need to
        add each game's pfx directory as a separate root.
        """
        roots = []
        prefixes_dir = self._get_proton_prefixes_path()

        if not prefixes_dir.exists():
            return roots

        for item in prefixes_dir.iterdir():
            if item.is_dir():
                # Proton-style prefix: game_name/pfx/drive_c/...
                pfx_dir = item / "pfx"
                if pfx_dir.exists() and (pfx_dir / "drive_c").exists():
                    roots.append({
                        "path": str(pfx_dir),
                        "store": "otherWine",
                    })
                # Standard Wine prefix: game_name/drive_c/...
                elif (item / "drive_c").exists():
                    roots.append({
                        "path": str(item),
                        "store": "otherWine",
                    })

        return roots

    def ensure_config(self) -> bool:
        """Generate/update Ludusavi config if needed.

        Returns True if config was created/updated, False if unchanged.
        """
        backup_path = self._get_backup_path()
        proton_roots = self._find_proton_prefix_roots()

        # Desired config structure
        desired_config = {
            "runtime": {"threads": 0},  # Auto-detect
            "manifest": {"enable": True},
            "language": "en-US",
            "theme": "dark",
            "roots": proton_roots,
            "backup": {
                "path": str(backup_path),
                "ignoredGames": [],
                "filter": {
                    "excludeStoreScreenshots": False,
                    "cloud": {"exclude": False, "epic": False, "gog": False, "origin": False, "steam": False, "uplay": False},
                    # Ignore standard Linux paths - only backup from proton prefixes
                    "ignoredPaths": ["~/.config", "~/.local/share", "~/.local/state"],
                },
                "toggledPaths": {},
                "toggledRegistry": {},
                "sort": {"key": "status", "reversed": False},
                "retention": {"full": 1, "differential": 0},
                "format": {
                    "chosen": "simple",
                    "zip": {"compression": "deflate"},
                    "compression": {"deflate": {"level": 6}},
                },
            },
            "restore": {
                "path": str(backup_path),
                "ignoredGames": [],
                "toggledPaths": {},
                "toggledRegistry": {},
                "sort": {"key": "status", "reversed": False},
            },
            "scan": {
                "showDeselectedGames": True,
                "showUnchangedGames": True,
                "showUnscannedGames": True,
            },
            "cloud": {"remote": None, "path": "", "synchronize": False},
            "apps": {"rclone": {"path": "", "arguments": ""}},
            "customGames": [],
        }

        # Ensure config directory exists
        self.LUDUSAVI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

        # Check if config exists and compare
        if self.LUDUSAVI_CONFIG_PATH.exists():
            try:
                with open(self.LUDUSAVI_CONFIG_PATH) as f:
                    existing = yaml.safe_load(f) or {}

                # Check if backup path matches
                existing_backup_path = existing.get("backup", {}).get("path", "")
                existing_restore_path = existing.get("restore", {}).get("path", "")
                existing_roots = existing.get("roots", [])

                # Extract existing root paths for comparison
                existing_root_paths = {r.get("path") for r in existing_roots}
                new_root_paths = {r.get("path") for r in proton_roots}

                if (existing_backup_path == str(backup_path) and
                    existing_restore_path == str(backup_path) and
                    new_root_paths <= existing_root_paths):  # All new roots are already present
                    log.debug("Ludusavi config is up to date")
                    return False

                # Update existing config with new paths
                existing.setdefault("backup", {})["path"] = str(backup_path)
                existing.setdefault("restore", {})["path"] = str(backup_path)

                # Add any missing proton roots
                for root in proton_roots:
                    if root["path"] not in existing_root_paths:
                        existing.setdefault("roots", []).append(root)

                desired_config = existing

            except (yaml.YAMLError, OSError) as e:
                log.warning(f"Could not read existing Ludusavi config: {e}")

        # Ensure backup directory exists
        backup_path.mkdir(parents=True, exist_ok=True)

        # Write config
        with open(self.LUDUSAVI_CONFIG_PATH, "w") as f:
            yaml.dump(desired_config, f, default_flow_style=False, sort_keys=False)

        log.info(f"Updated Ludusavi config: backup_path={backup_path}, {len(proton_roots)} prefix roots")
        return True

    def _run_ludusavi(self, args: list[str], capture_output: bool = True) -> subprocess.CompletedProcess:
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

    def _parse_api_response(self, output: str) -> dict | None:
        """Parse JSON API response from ludusavi."""
        if not output:
            return None

        try:
            return json.loads(output)
        except json.JSONDecodeError as e:
            log.error(f"Failed to parse ludusavi output: {e}")
            return None

    def backup_game(self, game_title: str, force: bool = True) -> OperationResult:
        """Backup saves for a specific game.

        Args:
            game_title: The game title to backup
            force: If True, backup even if no changes detected

        Returns:
            OperationResult with success status and details
        """
        self.ensure_config()

        args = ["backup", "--api"]
        if force:
            args.append("--force")
        args.append(game_title)

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            log.error(f"Ludusavi backup failed for {game_title}: {result.stderr}")
            return OperationResult(
                success=False,
                error_message=result.stderr or "Backup failed",
            )

        # Parse response
        response = self._parse_api_response(result.stdout)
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

    def has_local_changes(self, game_title: str) -> bool:
        """Check if a game has local save changes that need to be backed up.

        Uses Ludusavi's preview mode to check without actually backing up.

        Args:
            game_title: The game title to check

        Returns:
            True if there are local changes to backup, False otherwise
        """
        self.ensure_config()

        # Use --preview to check without backing up
        args = ["backup", "--preview", "--api", game_title]
        result = self._run_ludusavi(args)

        if result.returncode != 0:
            log.debug(f"Ludusavi preview failed for {game_title}: {result.stderr}")
            return False

        # Parse response
        response = self._parse_api_response(result.stdout)
        if not response:
            return False

        # Check if any files would be backed up
        games = response.get("games", {})
        if not games:
            return False

        # Check if the game has any files with changes
        game_info = games.get(game_title, {})
        files = game_info.get("files", {})

        # If there are files and any have changes, return True
        for file_path, file_info in files.items():
            # Ludusavi marks files that need backup
            if file_info.get("change") in ["new", "different", "same"]:
                return True

        return False

    def backup_all(self, force: bool = True) -> OperationResult:
        """Backup saves for all games.

        Args:
            force: If True, backup even if no changes detected

        Returns:
            OperationResult with success status and details
        """
        self.ensure_config()

        args = ["backup", "--api"]
        if force:
            args.append("--force")

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            log.error(f"Ludusavi backup all failed: {result.stderr}")
            return OperationResult(
                success=False,
                error_message=result.stderr or "Backup failed",
            )

        # Parse response
        response = self._parse_api_response(result.stdout)
        if not response:
            return OperationResult(success=True)

        overall = response.get("overall", {})
        processed = overall.get("processedGames", 0)
        total = overall.get("totalGames", 0)

        # Extract game names
        games = response.get("games", {})
        processed_games = list(games.keys()) if games else []

        return OperationResult(
            success=True,
            games_processed=processed,
            games_total=total,
            processed_games=processed_games,
        )

    def restore_game(self, game_title: str, force: bool = True) -> OperationResult:
        """Restore saves for a specific game.

        Args:
            game_title: The game title to restore
            force: If True, overwrite existing saves

        Returns:
            OperationResult with success status and details
        """
        self.ensure_config()

        args = ["restore", "--api"]
        if force:
            args.append("--force")
        args.append(game_title)

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            log.error(f"Ludusavi restore failed for {game_title}: {result.stderr}")
            return OperationResult(
                success=False,
                error_message=result.stderr or "Restore failed",
            )

        # Parse response
        response = self._parse_api_response(result.stdout)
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

    def restore_all(self, force: bool = True, skip_games: list[str] | None = None) -> OperationResult:
        """Restore saves for all games.

        Args:
            force: If True, overwrite existing saves
            skip_games: List of game titles to skip (e.g., games with conflicts)

        Returns:
            OperationResult with success status and details
        """
        self.ensure_config()

        args = ["restore", "--api"]
        if force:
            args.append("--force")

        # If we have games to skip, we need to get the list of all games and filter
        if skip_games:
            from .save_sessions import sanitize_game_title
            # Get all games with backups from the backup directory
            backup_path = Path(self.config.ludusavi_backup_path).expanduser()
            if backup_path.exists():
                all_games = [d.name for d in backup_path.iterdir() if d.is_dir()]
                # Filter out skipped games (comparing sanitized names)
                skip_sanitized = {sanitize_game_title(g) for g in skip_games}
                games_to_restore = [g for g in all_games if g not in skip_sanitized]
                if games_to_restore:
                    args.extend(games_to_restore)
                else:
                    # All games are skipped
                    return OperationResult(success=True, games_processed=0)

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            log.error(f"Ludusavi restore all failed: {result.stderr}")
            return OperationResult(
                success=False,
                error_message=result.stderr or "Restore failed",
            )

        # Parse response
        response = self._parse_api_response(result.stdout)
        if not response:
            return OperationResult(success=True)

        overall = response.get("overall", {})
        processed = overall.get("processedGames", 0)
        total = overall.get("totalGames", 0)

        # Extract game names
        games = response.get("games", {})
        processed_games = list(games.keys()) if games else []

        return OperationResult(
            success=True,
            games_processed=processed,
            games_total=total,
            processed_games=processed_games,
        )

    def get_backup_info(self, game_title: str) -> BackupInfo:
        """Get backup status for a specific game.

        Args:
            game_title: The game title to check

        Returns:
            BackupInfo with backup status details
        """
        backup_path = self._get_backup_path()

        # Try to find a backup directory for this game
        # Ludusavi sanitizes the game's title for the directory name
        from .save_sessions import sanitize_game_title
        game_backup_path = backup_path / sanitize_game_title(game_title)

        if not game_backup_path.exists():
            return BackupInfo(
                game_title=game_title,
                has_backup=False,
            )

        # Count files and calculate size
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

    def preview_backup(self, game_title: str | None = None) -> OperationResult:
        """Preview what would be backed up without actually doing it.

        Args:
            game_title: Optional specific game to preview, or all games if None

        Returns:
            OperationResult with preview details
        """
        self.ensure_config()

        args = ["backup", "--api", "--preview"]
        if game_title:
            args.append(game_title)

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            return OperationResult(
                success=False,
                error_message=result.stderr or "Preview failed",
            )

        response = self._parse_api_response(result.stdout)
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

    def preview_restore(self, game_title: str | None = None) -> OperationResult:
        """Preview what would be restored without actually doing it.

        Args:
            game_title: Optional specific game to preview, or all games if None

        Returns:
            OperationResult with preview details
        """
        self.ensure_config()

        args = ["restore", "--api", "--preview"]
        if game_title:
            args.append(game_title)

        result = self._run_ludusavi(args)

        if result.returncode != 0:
            return OperationResult(
                success=False,
                error_message=result.stderr or "Preview failed",
            )

        response = self._parse_api_response(result.stdout)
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

    @staticmethod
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

"""Ludusavi save game backup/restore manager."""

import logging
from dataclasses import dataclass
from pathlib import Path

from ..data.launcher_config import Config
from . import ludusavi_cli as cli
from . import ludusavi_config as config_gen

log = logging.getLogger("launcher.ludusavi")


@dataclass
class BackupInfo:
    """Information about a game's backup status."""

    game_title: str
    has_backup: bool
    backup_path: Path | None = None
    file_count: int = 0
    total_size: int = 0  # bytes


# Re-export OperationResult from CLI module
OperationResult = cli.OperationResult


class LudusaviManager:
    """Manages Ludusavi backup/restore operations."""

    def __init__(self, config: Config | None = None):
        self.config = config or Config()

    def _get_backup_path(self) -> Path:
        """Get the configured backup path."""
        return Path(self.config.ludusavi_backup_path).expanduser()

    def _get_proton_prefixes_path(self) -> Path:
        """Get the proton prefixes path."""
        return Path.home() / ".proton_prefixes"

    def ensure_config(self) -> bool:
        """Generate/update Ludusavi config if needed."""
        return config_gen.ensure_config(
            self._get_backup_path(),
            self._get_proton_prefixes_path(),
        )

    def backup_game(self, game_title: str, force: bool = True) -> OperationResult:
        """Backup saves for a specific game."""
        self.ensure_config()
        return cli.backup_game(game_title, force)

    def has_local_changes(self, game_title: str) -> bool:
        """Check if a game has local save changes that need backup."""
        self.ensure_config()
        return cli.has_local_changes(game_title)

    def backup_all(self, force: bool = True) -> OperationResult:
        """Backup saves for all games."""
        self.ensure_config()
        return cli.backup_all(force)

    def restore_game(self, game_title: str, force: bool = True) -> OperationResult:
        """Restore saves for a specific game."""
        self.ensure_config()
        return cli.restore_game(game_title, force)

    def restore_all(self, force: bool = True, skip_games: list[str] | None = None) -> OperationResult:
        """Restore saves for all games."""
        self.ensure_config()

        if skip_games:
            from ..save_sessions import sanitize_game_title
            backup_path = Path(self.config.ludusavi_backup_path).expanduser()
            if backup_path.exists():
                all_games = [d.name for d in backup_path.iterdir() if d.is_dir()]
                skip_sanitized = {sanitize_game_title(g) for g in skip_games}
                games_to_restore = [g for g in all_games if g not in skip_sanitized]
                if not games_to_restore:
                    return OperationResult(success=True, games_processed=0)
                return cli.restore_all(force, games_to_restore)

        return cli.restore_all(force)

    def get_backup_info(self, game_title: str) -> BackupInfo:
        """Get backup status for a specific game."""
        backup_path = self._get_backup_path()

        from ..save_sessions import sanitize_game_title
        game_backup_path = backup_path / sanitize_game_title(game_title)

        if not game_backup_path.exists():
            return BackupInfo(
                game_title=game_title,
                has_backup=False,
            )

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
        """Preview what would be backed up without actually doing it."""
        self.ensure_config()
        return cli.preview_backup(game_title)

    def preview_restore(self, game_title: str | None = None) -> OperationResult:
        """Preview what would be restored without actually doing it."""
        self.ensure_config()
        return cli.preview_restore(game_title)

    @staticmethod
    def is_available() -> bool:
        """Check if ludusavi is installed and available."""
        return cli.is_available()

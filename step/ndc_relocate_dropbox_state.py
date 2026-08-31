import logging
import shutil
from pathlib import Path

from util.shell import user_home

logger = logging.getLogger(__name__)

_DROPBOX_STATE_DIRS = (".dropbox", ".dropbox-dist")


def _setup_dropbox_state_paths(
    username: str,
    *,
    user_home_fn=user_home,
) -> None:
    """Keep all Dropbox state and update artifacts in its app-local HOME."""
    home = user_home_fn(username)
    dropbox_home = home / "app/Dropbox"
    dropbox_home.mkdir(parents=True, exist_ok=True)

    for state_dir in _DROPBOX_STATE_DIRS:
        legacy_path = home / state_dir
        app_path = dropbox_home / state_dir
        _relocate_dropbox_directory(legacy_path, app_path)

    # Dropbox's updater leaves these names when it replaces an installation.
    # Relocate real directories into the private app home and remove only the
    # known stale symlink produced by the previous symlink-based setup.
    expected_dist = dropbox_home / ".dropbox-dist"
    for pattern in (".dropbox-dist-old-*", ".dropbox-dist-tmp-*"):
        for legacy_path in sorted(home.glob(pattern)):
            if legacy_path.is_symlink():
                if legacy_path.resolve(strict=False) == expected_dist.resolve(
                    strict=False
                ):
                    legacy_path.unlink()
                    logger.info("Removed stale Dropbox updater link %s", legacy_path)
                    continue
                raise RuntimeError(
                    f"Cannot relocate unexpected Dropbox updater link {legacy_path}"
                )
            _relocate_dropbox_directory(
                legacy_path, dropbox_home / legacy_path.name
            )


def _relocate_dropbox_directory(source: Path, target: Path) -> None:
    """Move a Dropbox directory into app storage without merging conflicts."""
    if source.is_symlink():
        if source.resolve(strict=False) == target.resolve(strict=False):
            source.unlink()
            logger.info("Removed Dropbox compatibility link %s", source)
            return
        raise RuntimeError(f"Cannot relocate unexpected Dropbox link {source}")

    if not source.exists():
        if not target.exists() and not target.is_symlink():
            target.mkdir(parents=True, exist_ok=True)
        return
    if not source.is_dir():
        raise RuntimeError(f"Cannot relocate non-directory Dropbox path {source}")

    if target.is_symlink():
        raise RuntimeError(f"Cannot relocate Dropbox state: target is a link {target}")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        logger.info("Relocated Dropbox directory %s to %s", source, target)
        return
    if not target.is_dir():
        raise RuntimeError(
            f"Cannot relocate Dropbox state: target is not a directory {target}"
        )

    for child in source.iterdir():
        destination = target / child.name
        if destination.exists() or destination.is_symlink():
            raise RuntimeError(
                "Cannot relocate Dropbox state: both "
                f"{child} and {destination} exist"
            )
        shutil.move(str(child), str(destination))
    source.rmdir()
    logger.info("Merged Dropbox directory %s into %s", source, target)

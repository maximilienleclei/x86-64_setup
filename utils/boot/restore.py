import logging
from utils import shell

logger = logging.getLogger(__name__)

SUBVOLUMES = {
    "@": "/",
    "@clean": None,
    "@persist": "/persist"
}


def restore(config) -> bool:
    logger.info("Restoring @ from @clean...")
    if not restore_commat_from_commat_clean():
        logger.error("Failed to restore root filesystem")
        return False

    logger.info("Mounting persist directories...")
    if not mount_persist_dirs(config.persist.dirs):
        logger.error("Failed to mount persist directories")
        return False

    logger.info("Restoring persist files...")
    if not restore_persist_files(config.persist.files):
        logger.error("Failed to restore persist files")
        return False

    logger.info("Restoring dotfiles...")
    if not restore_dotfiles(config.username):
        logger.error("Failed to restore dotfiles")
        return False

    logger.info("Boot restoration complete!")
    return True


def restore_commat_from_commat_clean() -> bool:
    result = shell.run(f"btrfs subvolume delete {SUBVOLUMES['@']}")
    if not result.succeeded:
        return False
    result = shell.run(f"btrfs subvolume snapshot {SUBVOLUMES['@clean']} {SUBVOLUMES['@']}")
    return result.succeeded


def mount_persist_dirs(dirs: list[str]) -> bool:
    for directory in dirs:
        source = f"{SUBVOLUMES['@persist']}{directory}"
        target = f"{SUBVOLUMES['@']}{directory}"
        result = shell.run(f"mount --bind {source} {target}")
        if not result.succeeded:
            return False
    return True


def restore_persist_files(files: list[str]) -> bool:
    for file_path in files:
        source = f"{SUBVOLUMES['@persist']}{file_path}"
        target = f"{SUBVOLUMES['@']}{file_path}"
        result = shell.run(f"mkdir -p $(dirname {target})")
        if not result.succeeded:
            return False
        result = shell.run(f"cp {source} {target}")
        if not result.succeeded:
            return False
    return True


def restore_dotfiles(username: str) -> bool:
    source = "../config/dotfiles/"
    target = f"{SUBVOLUMES['@']}/home/{username}/"
    result = shell.run(f"cp -r {source} {target}")
    return result.succeeded



import logging
from pathlib import Path
from utils.shell import run_cmd

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).parent.parent.parent
DOTFILES_DIR = PROJECT_ROOT / "dotfiles"

SUBVOLUMES = {
    "@": "/",
    "@clean": None,
    "@persist": "/persist",
    "@pkg": "/var/cache",
    "@log": "/var/log"
}


def restore(config):
    logger.info("Restoring @ from @clean...")
    restore_commat_from_commat_clean()

    logger.info("Mounting persist directories...")
    mount_persist_dirs(config.persist.dirs)

    logger.info("Restoring persist files...")
    restore_persist_files(config.persist.files)

    logger.info("Restoring dotfiles...")
    restore_dotfiles(config.username, config.hostname)

    logger.info("Boot restoration complete!")


def restore_commat_from_commat_clean():
    run_cmd(f"btrfs subvolume delete {SUBVOLUMES['@']}")
    run_cmd(f"btrfs subvolume snapshot {SUBVOLUMES['@clean']} {SUBVOLUMES['@']}")


def mount_persist_dirs(dirs: list[str]):
    for directory in dirs:
        source = f"{SUBVOLUMES['@persist']}{directory}"
        target = f"{SUBVOLUMES['@']}{directory}"
        run_cmd(f"mount --bind {source} {target}")


def restore_persist_files(files: list[str]):
    for file_path in files:
        source = f"{SUBVOLUMES['@persist']}{file_path}"
        target = f"{SUBVOLUMES['@']}{file_path}"
        run_cmd(f"mkdir -p $(dirname {target})")
        run_cmd(f"cp {source} {target}")


def restore_dotfiles(username: str, hostname: str):
    target = f"{SUBVOLUMES['@']}/home/{username}/"

    common_source = DOTFILES_DIR / "all"
    run_cmd(f"cp -r {common_source}/ {target}")

    host_source = DOTFILES_DIR / hostname
    if host_source.exists():
        run_cmd(f"cp -r {host_source}/ {target}")



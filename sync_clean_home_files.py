import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from utils.shell import run_cmd
from config.loader import load_config
from config.utils import detect_hostname

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')

PROJECT_ROOT = Path(__file__).parent
CLEAN_MOUNT = "/mnt/clean"


@contextmanager
def mount_clean():
    """Mount @clean subvolume for updates."""
    run_cmd(f"mkdir -p {CLEAN_MOUNT}")
    run_cmd(f"mount -o subvol=@clean /dev/mapper/root {CLEAN_MOUNT}")
    try:
        yield CLEAN_MOUNT
    finally:
        run_cmd(f"umount {CLEAN_MOUNT}")
        run_cmd(f"rm -r {CLEAN_MOUNT}")


if __name__ == "__main__":

    if os.geteuid() != 0:                                                                                                                                 
        logger.error("This script must be run with sudo")                                                                                                 
        sys.exit(1)

    hostname = detect_hostname()
    config = load_config(hostname)

    logger.info(f"Syncing clean home files for {config.username} ({hostname})")

    clean_home_files_dir = PROJECT_ROOT / "clean_home_files"

    def rsync_to_home(home_path: str):
        # Sync clean_home_files/all/ to home
        run_cmd(f"rsync -av {clean_home_files_dir}/all/ {home_path}/")
        # Sync hostname-specific clean home files (overwrites if exists)
        host_clean_home_files = clean_home_files_dir / hostname
        if host_clean_home_files.exists():
            run_cmd(f"rsync -av {host_clean_home_files}/ {home_path}/")

    # Sync to live home
    rsync_to_home(f"/home/{config.username}")
    # Sync to @clean home via mount
    with mount_clean() as clean:
        rsync_to_home(f"{clean}/home/{config.username}")

    logger.info("Clean home files synced successfully")

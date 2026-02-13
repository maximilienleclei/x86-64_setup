import logging
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from util.shell import run_cmd
from util.dot_desktop import remove_uninstalled_desktop_files
from config.loader import load_config
from config.util import detect_hostname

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

    logger.info(f"Syncing home files for {config.username} ({hostname})")

    home_file_dir = PROJECT_ROOT / "home_file"

    def rsync_to_home(home_path: str):
        # Sync home_file/all/ to home
        run_cmd(f"rsync -av {home_file_dir}/all/ {home_path}/")
        # Sync hostname-specific home files (overwrites if exists)
        host_home_file = home_file_dir / hostname
        if host_home_file.exists():
            run_cmd(f"rsync -av {host_home_file}/ {home_path}/")

    # Sync to live home
    live_home = f"/home/{config.username}"
    rsync_to_home(live_home)
    remove_uninstalled_desktop_files(
        Path(live_home) / ".local/share/applications", run_cmd
    )

    # Sync to @clean home via mount
    with mount_clean() as clean:
        clean_home = f"{clean}/home/{config.username}"
        rsync_to_home(clean_home)
        remove_uninstalled_desktop_files(
            Path(clean_home) / ".local/share/applications", run_cmd
        )

    logger.info("Home files synced successfully")

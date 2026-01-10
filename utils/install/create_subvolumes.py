import logging
from utils.shell import run_cmd
from utils.boot import SUBVOLUMES

logger = logging.getLogger(__name__)


def setup_subvolumes():
    logger.info("Setting up subvolumes...")

    run_cmd("mount /dev/mapper/root /mnt")

    for subvol_name, subvol_mount in SUBVOLUMES.items():
        if not subvol_mount:
            continue
        logger.info(f"Creating {subvol_name}...")
        run_cmd(f"btrfs subvolume create /mnt/{subvol_name}")

    run_cmd("umount /mnt")

    logger.info("Subvolumes created")

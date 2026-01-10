import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def mount_subvolumes(main_disk: str):
    logger.info("Mounting subvolumes...")

    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@ /dev/mapper/root /mnt")
    run_cmd("mkdir -p /mnt/persist")
    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@persist /dev/mapper/root /mnt/persist")

    logger.info("Subvolumes mounted")


def mount_boot(main_disk: str):
    logger.info("Mounting boot partition...")

    run_cmd("mkdir -p /mnt/boot")
    run_cmd(f"mount {main_disk}p1 /mnt/boot")

    logger.info("Boot partition mounted")

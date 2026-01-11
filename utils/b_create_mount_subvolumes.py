import logging
from utils.shell import run_cmd
from config.utils import get_partition

logger = logging.getLogger(__name__)


SUBVOLUMES = {
    "@": "/",
    "@clean": None,
    "@persist": "/persist"
}

def create_mount_subvolumes(main_disk: str):
    create_subvolumes()
    mount_subvolumes(main_disk)
    mount_boot(main_disk)

def create_subvolumes():
    run_cmd("mount /dev/mapper/root /mnt")
    for subvol_name, subvol_mount in SUBVOLUMES.items():
        if not subvol_mount:
            continue
        logger.info(f"Creating {subvol_name}...")
        run_cmd(f"btrfs subvolume create /mnt/{subvol_name}")
    run_cmd("umount /mnt")


def mount_subvolumes(main_disk: str):
    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@ /dev/mapper/root /mnt")
    run_cmd("mkdir -p /mnt/persist")
    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@persist /dev/mapper/root /mnt/persist")


def mount_boot(main_disk: str):
    run_cmd("mkdir -p /mnt/boot")
    run_cmd(f"mount {get_partition(main_disk, 1)} /mnt/boot")

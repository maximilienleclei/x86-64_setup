import logging
from utils.shell import run_cmd
from utils.misc import get_partition

logger = logging.getLogger(__name__)


SUBVOLUMES = {
    "@": "/",
    "@clean": None,
    "@persist": "/persist"
}

def b_create_mount_subvolumes_install(main_disk: str):
    # For fresh install: create subvolumes and mount everything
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


def b_create_mount_subvolumes_rebuild(main_disk: str, btrfs_root: str = "/mnt/btrfs_root", rebuild_mount: str = "/mnt/rebuild"):
    # For rebuild: prepare rebuild environment with fresh subvolume
    # Mount btrfs root to access all subvolumes
    run_cmd(f"mkdir -p {btrfs_root}")
    run_cmd(f"mount /dev/mapper/root {btrfs_root}")

    # Delete old @rebuild_clean if exists, create fresh one
    run_cmd(f"btrfs subvolume delete {btrfs_root}/@rebuild_clean", exit_on_non_zero_returncode=False)
    run_cmd(f"btrfs subvolume create {btrfs_root}/@rebuild_clean")

    # Mount @rebuild_clean for setup
    run_cmd(f"mkdir -p {rebuild_mount}")
    run_cmd(f"mount -o subvol=@rebuild_clean /dev/mapper/root {rebuild_mount}")

    # Mount boot partition (needed for bootloader setup)
    run_cmd(f"mkdir -p {rebuild_mount}/boot")
    run_cmd(f"mount {get_partition(main_disk, 1)} {rebuild_mount}/boot")



import logging
from utils.shell import run_cmd
from utils.misc import get_partition

logger = logging.getLogger(__name__)


def b_create_mount_subvolumes(main_disk: str, mode: str = "install"):
    # Mount btrfs root to create/recreate subvolumes
    run_cmd("mkdir -p /mnt/btrfs_root/")
    run_cmd("mount /dev/mapper/root /mnt/btrfs_root")
    # Make /mnt/btrfs_root a private mount to prevent operations from affecting live system
    run_cmd("mount --make-rprivate /mnt/btrfs_root")

    if mode == "install":
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@")
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@clean")
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@build")
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@persist")
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@storage")
    elif mode == "rebuild":
        # Clean up any leftover subvolumes from interrupted previous rebuild
        # Delete @build if it exists (in case previous rebuild was interrupted)
        run_cmd("btrfs subvolume delete -R /mnt/btrfs_root/@build", exit_on_non_zero_returncode=False)
        # Delete @clean.old if it exists (in case previous rebuild was interrupted during promotion)
        run_cmd("btrfs subvolume delete -R -c /mnt/btrfs_root/@clean.old", exit_on_non_zero_returncode=False)
        # Recreate @build for rebuild
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@build")
        # Create @storage if it doesn't exist (may be missing from older installs)
        run_cmd("btrfs subvolume create /mnt/btrfs_root/@storage", exit_on_non_zero_returncode=False)

    run_cmd("umount /mnt/btrfs_root")
    run_cmd("rm -r /mnt/btrfs_root/")

    run_cmd("mkdir -p /mnt/build/")
    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@build /dev/mapper/root /mnt/build")
    # Make /mnt/build a private mount to prevent unmounts from propagating to live system
    run_cmd("mount --make-rprivate /mnt/build")

    run_cmd("mkdir -p /mnt/build/persist")
    run_cmd("mount -o compress=zstd:1,discard=async,noatime,subvol=@persist /dev/mapper/root /mnt/build/persist")
    
    run_cmd("mkdir -p /mnt/build/boot")
    run_cmd(f"mount {get_partition(main_disk, 1)} /mnt/build/boot")

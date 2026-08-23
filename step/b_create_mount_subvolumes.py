import logging
from pathlib import Path
from typing import Literal
from util.shell import run_cmd, BUILD_ROOT
from util.misc import get_partition

logger = logging.getLogger(__name__)

SubvolumeMode = Literal["install", "update"]


def b_create_mount_subvolumes(main_disk: str, mode: SubvolumeMode = "install") -> None:
    """Create and mount btrfs subvolumes for the immutable system."""
    btrfs_root = "/mnt/btrfs_root"

    # Mount btrfs root to create/recreate subvolumes
    run_cmd(f"mkdir -p {btrfs_root}")
    run_cmd(f"mount /dev/mapper/root {btrfs_root}")
    run_cmd(f"mount --make-rprivate {btrfs_root}")

    if mode == "install":
        _create_initial_subvolumes(btrfs_root)
    elif mode == "update":
        _prepare_rebuild_subvolumes(btrfs_root)

    run_cmd(f"umount {btrfs_root}")
    run_cmd(f"rm -r {btrfs_root}")

    _mount_build_environment(main_disk)


def _create_initial_subvolumes(btrfs_root: str) -> None:
    """Create all subvolumes for a fresh install."""
    run_cmd(f"btrfs subvolume create {btrfs_root}/@")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@clean")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@build")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@persist")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@storage")


def _prepare_rebuild_subvolumes(btrfs_root: str) -> None:
    """Prepare subvolumes for a rebuild (clean up leftovers, recreate @build)."""
    # Delete @build if it exists (in case previous rebuild was interrupted)
    run_cmd(f"btrfs subvolume delete -R {btrfs_root}/@build", exit_on_non_zero_returncode=False)
    # Delete @clean.old if it exists (in case previous rebuild was interrupted during promotion)
    run_cmd(f"btrfs subvolume delete -R -c {btrfs_root}/@clean.old", exit_on_non_zero_returncode=False)
    # Recreate @build for rebuild
    run_cmd(f"btrfs subvolume create {btrfs_root}/@build")
    # Create @storage if it doesn't exist (may be missing from older installs)
    run_cmd(f"btrfs subvolume create {btrfs_root}/@storage", exit_on_non_zero_returncode=False)


def _mount_build_environment(main_disk: str) -> None:
    """Mount the build environment with @build, @persist, and boot partitions."""
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    run_cmd(f"mount -o compress=zstd:1,discard=async,noatime,subvol=@build /dev/mapper/root {BUILD_ROOT}")
    run_cmd(f"mount --make-rprivate {BUILD_ROOT}")

    persist_dir = BUILD_ROOT / "persist"
    persist_dir.mkdir(parents=True, exist_ok=True)
    run_cmd(f"mount -o compress=zstd:1,discard=async,noatime,subvol=@persist /dev/mapper/root {persist_dir}")

    previous_dir = Path("/mnt/previous")
    previous_dir.mkdir(parents=True, exist_ok=True)
    run_cmd(
        f"mount -o ro,compress=zstd:1,noatime,subvol=@clean "
        f"/dev/mapper/root {previous_dir}"
    )
    run_cmd(f"mount --make-rprivate {previous_dir}")

    boot_dir = BUILD_ROOT / "boot"
    boot_dir.mkdir(parents=True, exist_ok=True)
    run_cmd(f"mount {get_partition(main_disk, 1)} {boot_dir}")

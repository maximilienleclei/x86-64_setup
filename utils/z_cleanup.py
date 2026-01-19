import signal
import os
from utils.shell import run_cmd


def z_cleanup(main_disk: str | None = None, success: bool = False):
    """
    Cleanup after build/rebuild.

    Args:
        main_disk: If provided, close LUKS and probe partitions
        success: If True, promote @build to @clean. If False, preserve existing @clean.
    """
    original_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)

    try:
        # Unmount build environment
        run_cmd("umount -R /mnt/build", exit_on_non_zero_returncode=False)
        if os.path.exists("/mnt/build"):
            run_cmd("rm -r /mnt/build")

        # Handle subvolume finalization
        run_cmd("mkdir -p /mnt/btrfs_root")
        run_cmd("mount /dev/mapper/root /mnt/btrfs_root")
        # Make /mnt/btrfs_root a private mount to prevent operations from affecting live system
        run_cmd("mount --make-rprivate /mnt/btrfs_root")

        if success:
            # Build succeeded: promote @build to @clean atomically
            # Use rename-then-delete pattern to ensure @clean always exists during transition
            if os.path.exists("/mnt/btrfs_root/@clean"):
                # Step 1: Rename old @clean to @clean.old (atomic operation)
                run_cmd("mv /mnt/btrfs_root/@clean /mnt/btrfs_root/@clean.old")

            # Step 2: Create new @clean from @build
            run_cmd("btrfs subvolume snapshot /mnt/btrfs_root/@build /mnt/btrfs_root/@clean")

            # Step 3: Delete old @clean.old if it exists (now safe - new @clean exists)
            if os.path.exists("/mnt/btrfs_root/@clean.old"):
                run_cmd("btrfs subvolume delete -R -c /mnt/btrfs_root/@clean.old")

        # Always delete @build (it's either been promoted or is a failed attempt)
        if os.path.exists("/mnt/btrfs_root/@build"):
            run_cmd("btrfs subvolume delete -R /mnt/btrfs_root/@build")

        run_cmd("umount -R /mnt/btrfs_root")
        run_cmd("rm -r /mnt/btrfs_root")

        if main_disk:
            run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
            run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)
    finally:
        signal.signal(signal.SIGINT, original_sigint)

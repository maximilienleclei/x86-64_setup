import os
import signal
from pathlib import Path
from util.shell import run_cmd


def z_cleanup(main_disk: str | None = None, success: bool = False) -> None:
    """
    Cleanup after build/rebuild.

    Args:
        main_disk: If provided, close LUKS and probe partitions
        success: If True, promote @build to @clean. If False, preserve existing @clean.
    """
    # Ignore SIGINT during cleanup to prevent partial cleanup
    original_sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    build_root = Path("/mnt/build")
    btrfs_root = Path("/mnt/btrfs_root")

    try:
        # Kill any leftover processes from arch-chroot before unmounting
        run_cmd(f"fuser -km {build_root}", exit_on_non_zero_returncode=False)
        run_cmd("sync")
        run_cmd(f"umount -R {build_root}", exit_on_non_zero_returncode=False)
        if build_root.exists():
            run_cmd(f"rm -r {build_root}")

        # The read-only @clean mount is used to capture a legacy kernel
        # fallback before pacstrap overwrites the package-owned boot files.
        previous_root = Path("/mnt/previous")
        run_cmd(f"umount -R {previous_root}", exit_on_non_zero_returncode=False)
        if previous_root.exists():
            run_cmd(f"rm -r {previous_root}")

        # Handle subvolume finalization
        btrfs_root.mkdir(parents=True, exist_ok=True)
        run_cmd(f"mount /dev/mapper/root {btrfs_root}")
        run_cmd(f"mount --make-rprivate {btrfs_root}")

        if success:
            _promote_build_to_clean(btrfs_root)
            # A fresh install starts with an empty @ subvolume. Initialize it
            # from the golden image so first boot does not depend on the
            # initramfs restore hook succeeding before a root exists.
            if main_disk:
                _initialize_active_root(btrfs_root)

        # Always delete @build (it's either been promoted or is a failed attempt)
        build_subvol = btrfs_root / "@build"
        if build_subvol.exists():
            run_cmd(f"btrfs subvolume delete -R {build_subvol}")

        run_cmd(f"umount -R {btrfs_root}")
        run_cmd(f"rm -r {btrfs_root}")

        if main_disk:
            run_cmd("cryptsetup close root", exit_on_non_zero_returncode=False)
            run_cmd(f"partprobe {main_disk}", exit_on_non_zero_returncode=False)
    finally:
        signal.signal(signal.SIGINT, original_sigint)


def _promote_build_to_clean(btrfs_root: Path) -> None:
    """Atomically promote @build to @clean using rename-then-delete pattern."""
    clean_subvol = btrfs_root / "@clean"
    clean_old_subvol = btrfs_root / "@clean.old"
    build_subvol = btrfs_root / "@build"

    # Step 1: Rename old @clean to @clean.old (atomic operation)
    if clean_subvol.exists():
        run_cmd(f"mv {clean_subvol} {clean_old_subvol}")

    # Step 2: Create new @clean from @build
    run_cmd(f"btrfs subvolume snapshot {build_subvol} {clean_subvol}")

    # Step 3: Delete old @clean.old if it exists (now safe - new @clean exists)
    if clean_old_subvol.exists():
        run_cmd(f"btrfs subvolume delete -R -c {clean_old_subvol}")


def _initialize_active_root(btrfs_root: Path) -> None:
    """Create a bootable @ snapshot after a fresh install."""
    clean_subvol = btrfs_root / "@clean"
    active_subvol = btrfs_root / "@"
    new_subvol = btrfs_root / "@.new"
    old_subvol = btrfs_root / "@.old"

    if new_subvol.exists():
        run_cmd(f"btrfs subvolume delete -R -c {new_subvol}")
    if old_subvol.exists():
        run_cmd(f"btrfs subvolume delete -R -c {old_subvol}")

    # Snapshot first, so a failed snapshot leaves the current @ untouched.
    run_cmd(f"btrfs subvolume snapshot {clean_subvol} {new_subvol}")
    if active_subvol.exists():
        run_cmd(f"mv {active_subvol} {old_subvol}")
    run_cmd(f"mv {new_subvol} {active_subvol}")
    if old_subvol.exists():
        run_cmd(f"btrfs subvolume delete -R -c {old_subvol}")

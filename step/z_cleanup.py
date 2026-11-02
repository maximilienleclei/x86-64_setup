import os
import signal
from pathlib import Path
from util.shell import run_cmd
from util.boot_transaction import boot_transaction


def z_cleanup(main_disk: str | None = None, success: bool = False,
              boot_disk: str | None = None) -> None:
    """
    Cleanup after build/rebuild.

    Args:
        main_disk: If provided, close LUKS and probe partitions
        success: Publish boot files and promote @build only on success.
        boot_disk: Target disk for updates, without closing the live LUKS volume.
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

        # Handle subvolume finalization
        btrfs_root.mkdir(parents=True, exist_ok=True)
        run_cmd(f"mount /dev/mapper/root {btrfs_root}")
        run_cmd(f"mount --make-rprivate {btrfs_root}")

        if success:
            disk = boot_disk or main_disk
            if not disk:
                raise RuntimeError("A disk is required for boot publication")
            try:
                with boot_transaction(btrfs_root, disk):
                    _promote_build_to_clean(btrfs_root)
                    if main_disk:
                        _initialize_active_root(btrfs_root)
            except BaseException:
                _restore_clean(btrfs_root)
                raise
            # Keep the previous root until boot publication has committed.
            old = btrfs_root / "@clean.old"
            if old.exists():
                run_cmd(f"btrfs subvolume delete -R -c {old}")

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
    """Snapshot before promotion and retain the previous root until commit."""
    clean_subvol = btrfs_root / "@clean"
    clean_old_subvol = btrfs_root / "@clean.old"
    build_subvol = btrfs_root / "@build"

    next_subvol = btrfs_root / "@clean.next"
    # A failed snapshot must not move the working @clean out of the way.
    run_cmd(f"btrfs subvolume snapshot {build_subvol} {next_subvol}")
    if clean_subvol.exists():
        run_cmd(f"mv {clean_subvol} {clean_old_subvol}")
    run_cmd(f"mv {next_subvol} {clean_subvol}")


def _restore_clean(btrfs_root: Path) -> None:
    old = btrfs_root / "@clean.old"
    clean = btrfs_root / "@clean"
    if old.exists():
        if clean.exists():
            run_cmd(f"btrfs subvolume delete -R {clean}")
        run_cmd(f"mv {old} {clean}")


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

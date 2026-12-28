import logging
import re
import uuid
from pathlib import Path
from typing import Literal
from util.shell import holds_only_folders, mounts_under, run_cmd, BUILD_ROOT

logger = logging.getLogger(__name__)

SubvolumeMode = Literal["install", "update"]


def b_create_mount_subvolumes(main_disk: str, mode: SubvolumeMode = "install") -> None:
    """Create and mount btrfs subvolumes for the immutable system."""
    btrfs_root = "/mnt/btrfs_root"

    # Mounts left by an earlier build would be under the new one, and its
    # cleanup would reach them (build/z_cleanup.py).
    remaining = mounts_under(BUILD_ROOT)
    if remaining:
        raise RuntimeError(
            f"Still mounted under {BUILD_ROOT} from an earlier build "
            f"(reboot first): {', '.join(remaining)}"
        )

    # Mount btrfs root to create/recreate subvolumes
    run_cmd(f"mkdir -p {btrfs_root}")
    run_cmd(f"mount /dev/mapper/root {btrfs_root}")
    run_cmd(f"mount --make-rprivate {btrfs_root}")

    if mode == "install":
        _create_initial_subvolumes(btrfs_root)
    elif mode == "update":
        _prepare_rebuild_subvolumes(btrfs_root)

    _preserve_machine_identity(Path(btrfs_root), mode)

    run_cmd(f"umount {btrfs_root}")
    run_cmd(f"rmdir {btrfs_root}")

    _mount_build_environment(main_disk)


def _create_initial_subvolumes(btrfs_root: str) -> None:
    """Create all subvolumes for a fresh install."""
    run_cmd(f"btrfs subvolume create {btrfs_root}/@")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@clean")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@build")
    run_cmd(f"btrfs subvolume create {btrfs_root}/@persist")


def _prepare_rebuild_subvolumes(btrfs_root: str) -> None:
    """Prepare subvolumes for a rebuild (clean up leftovers, recreate @build)."""
    # An interrupted publication needs recovery before another build may start.
    if (Path(btrfs_root) / ".arch-setup-boot-backup").exists():
        raise RuntimeError("Unfinished boot publication: recover .arch-setup-boot-backup before updating")
    # Delete @build if it exists (in case previous rebuild was interrupted)
    if (Path(btrfs_root) / "@build").exists():
        run_cmd(f"btrfs subvolume delete -R {btrfs_root}/@build")
    # The last update committed but was interrupted while it was turning the
    # replaced image (@clean.old) into the previous build: finish that
    # (build/z_cleanup.py:_retire_replaced_image).
    if (
        (Path(btrfs_root) / "@clean.previous.old").exists()
        and (Path(btrfs_root) / "@clean.old").exists()
        and not (Path(btrfs_root) / "@clean.previous").exists()
    ):
        run_cmd(f"mv {btrfs_root}/@clean.old {btrfs_root}/@clean.previous")
    # Delete @clean.old if it exists (in case previous rebuild was interrupted during promotion)
    if (Path(btrfs_root) / "@clean.old").exists():
        run_cmd(f"btrfs subvolume delete -R -c {btrfs_root}/@clean.old")
    # Likewise for the previous build that a committed update replaced.
    if (Path(btrfs_root) / "@clean.previous.old").exists():
        run_cmd(f"btrfs subvolume delete -R -c {btrfs_root}/@clean.previous.old")
    # Remove a leftover unpublished snapshot only after checking recovery state.
    if (Path(btrfs_root) / "@clean.next").exists():
        run_cmd(f"btrfs subvolume delete -R {btrfs_root}/@clean.next")
    # Recreate @build for rebuild
    run_cmd(f"btrfs subvolume create {btrfs_root}/@build")
    _retire_storage_subvolume(Path(btrfs_root))


def _retire_storage_subvolume(root: Path) -> None:
    """Delete @storage, the main disk's former bulk storage (~/mnt/<main disk>), once nothing uses it.

    Only when it holds folders alone and is no longer mounted: the image that still mounts it
    runs until the next boot, so the update after that one deletes it.
    """
    storage = root / "@storage"
    if not storage.is_dir():
        return
    mounted_roots = [line.split()[3] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
    if any(root == "/@storage" or root.startswith("/@storage/") for root in mounted_roots):
        logger.info("@storage is still mounted: it is deleted by an update after the next boot")
        return
    if not holds_only_folders(storage):
        logger.warning(f"@storage is not empty: it stays (see what is in {storage})")
        return
    run_cmd(f"btrfs subvolume delete {storage}", check=False)


def _mount_build_environment(main_disk: str) -> None:
    """Stage /boot inside @build so failed builds cannot change the real ESP."""
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    run_cmd(f"mount -o compress=zstd:1,discard=async,noatime,subvol=@build /dev/mapper/root {BUILD_ROOT}")
    run_cmd(f"mount --make-rprivate {BUILD_ROOT}")

    persist_dir = BUILD_ROOT / "persist"
    persist_dir.mkdir(parents=True, exist_ok=True)
    run_cmd(f"mount -o compress=zstd:1,discard=async,noatime,subvol=@persist /dev/mapper/root {persist_dir}")

    boot_dir = BUILD_ROOT / "boot"
    boot_dir.mkdir(parents=True, exist_ok=True)
    # Do not mount the shared EFI partition here. Publish only after success.


def _preserve_machine_identity(root: Path, mode: SubvolumeMode) -> None:
    """Seed the build and boot restore source with one stable machine ID."""
    persistent = root / "@persist/etc/machine-id"
    installed = root / "@/etc/machine-id"
    if persistent.exists():
        identity = persistent.read_text().strip()
    elif mode == "update":
        # Read the installed target, never the identity of an install USB.
        identity = installed.read_text().strip()
    else:
        identity = uuid.uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", identity) or identity == "0" * 32:
        raise RuntimeError("Invalid machine ID; refusing to replace the machine identity")
    if not persistent.exists():
        persistent.parent.mkdir(parents=True, exist_ok=True)
        persistent.write_text(identity + "\n")
        persistent.chmod(0o444)
    build_identity = root / "@build/etc/machine-id"
    build_identity.parent.mkdir(parents=True, exist_ok=True)
    staged = build_identity.with_name("machine-id.x86-64-setup")
    staged.write_text(identity + "\n")
    staged.chmod(0o444)
    staged.replace(build_identity)

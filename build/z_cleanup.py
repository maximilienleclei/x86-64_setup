"""Step z: unmount the build and, on success, make it the next system.

Subvolumes at the Btrfs top level that this step deals with:

* ``@build``           the image that was just built.
* ``@clean``           the image every normal boot starts from.
* ``@clean.previous``  the image behind the boot menu entry "Arch (previous
  build)": the last image this machine is known to have booted.
* ``@failed``          the root of a boot that failed, kept by the initramfs
  hook when the previous build is booted instead (doc/BOOT_SAFETY.md).
* ``@clean.next``, ``@clean.old``  exist only while this step replaces
  ``@clean``: until the boot files are committed, ``@clean.old`` is the image
  to return to.
* ``@clean.previous.old``  exists only for a moment after the commit.
"""

import signal
import subprocess
from pathlib import Path

import util.shell
from util.boot_transaction import PREVIOUS_IMAGE, boot_transaction
from util.shell import mounts_under, run_cmd

# The initramfs hook of an image must understand this kernel parameter for
# the image to be usable as the previous build
# (config/system/mkinitcpio/impermanence/hook).
_SOURCE_PARAMETER = "impermanence_source"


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
    build_root = util.shell.BUILD_ROOT
    btrfs_root = Path("/mnt/btrfs_root")

    try:
        # Kill any leftover processes from arch-chroot before unmounting
        run_cmd(f"fuser -km {build_root}", check=False)
        run_cmd("sync")
        run_cmd(f"umount -R {build_root}", check=False)
        # Never delete through a mount that is still there: /mnt/build holds
        # bind mounts of every persisted directory, and a recursive delete
        # over them erased /persist on 2026-12-01. Stop instead; a reboot
        # unmounts it.
        remaining = mounts_under(build_root)
        if remaining:
            raise RuntimeError(
                f"Still mounted under {build_root}, nothing deleted "
                f"(reboot before the next build): {', '.join(remaining)}"
            )
        if build_root.exists():
            run_cmd(f"rmdir {build_root}")

        # Handle subvolume finalization
        btrfs_root.mkdir(parents=True, exist_ok=True)
        run_cmd(f"mount /dev/mapper/root {btrfs_root}")
        run_cmd(f"mount --make-rprivate {btrfs_root}")

        if success:
            disk = boot_disk or main_disk
            if not disk:
                raise RuntimeError("A disk is required for boot publication")
            # A fresh install (main_disk) has no earlier image to keep.
            rotate = main_disk is None and _clean_is_the_running_image(btrfs_root)
            try:
                with boot_transaction(btrfs_root, disk, rotate_previous=rotate):
                    _promote_build_to_clean(btrfs_root)
                    if main_disk:
                        _initialize_active_root(btrfs_root)
            except BaseException:
                _restore_clean(btrfs_root)
                raise
            # Boot files and root are committed; the replaced image is
            # @clean.old. Only now does it become the previous build or go.
            _retire_replaced_image(btrfs_root, rotate)

        # Always delete @build (it's either been promoted or is a failed attempt)
        build_subvol = btrfs_root / "@build"
        if build_subvol.exists():
            run_cmd(f"btrfs subvolume delete -R {build_subvol}")

        run_cmd(f"umount -R {btrfs_root}")
        run_cmd(f"rmdir {btrfs_root}")

        if main_disk:
            run_cmd("cryptsetup close root", check=False)
            run_cmd(f"partprobe {main_disk}", check=False)
    finally:
        signal.signal(signal.SIGINT, original_sigint)


def _subvolume_field(subvolume: Path, field: str) -> str | None:
    """Return one field ("UUID", "Parent UUID") of ``btrfs subvolume show``."""
    result = subprocess.run(
        ["btrfs", "subvolume", "show", str(subvolume)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        name, separator, value = line.strip().partition(":")
        if separator and name == field:
            return value.strip() or None
    return None


def _clean_is_the_running_image(btrfs_root: Path) -> bool:
    """Whether the current @clean should become the previous build.

    True only if the running system was booted from it: the running root
    ``@`` is then a snapshot of ``@clean``. That makes ``@clean`` an image
    that is known to boot, which is what the fallback entry must offer.

    False when the system runs from the previous build (the current
    ``@clean`` is the one that failed), when ``@clean`` was built but never
    booted (two updates without a reboot), and when the image is older than
    the fallback support in its initramfs hook. In all these cases the
    existing ``@clean.previous``, if any, stays the fallback.
    """
    clean = btrfs_root / "@clean"
    active = btrfs_root / "@"
    if not clean.exists() or not active.exists():
        return False
    hook = clean / "usr/lib/initcpio/hooks/impermanence"
    try:
        if _SOURCE_PARAMETER not in hook.read_text():
            return False
    except OSError:
        return False
    clean_uuid = _subvolume_field(clean, "UUID")
    return clean_uuid is not None and clean_uuid == _subvolume_field(active, "Parent UUID")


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
    """Undo a promotion that did not commit: @clean.old is @clean again."""
    old = btrfs_root / "@clean.old"
    clean = btrfs_root / "@clean"
    if old.exists():
        if clean.exists():
            run_cmd(f"btrfs subvolume delete -R {clean}")
        run_cmd(f"mv {old} {clean}")
    _delete_subvolume(btrfs_root / "@clean.next")


def _retire_replaced_image(btrfs_root: Path, rotate: bool) -> None:
    """After the commit: @clean.old becomes the previous build, or is deleted.

    With ``rotate`` the older previous build is renamed out of the way first
    and deleted last, so that @clean.previous exists again after two renames.
    The root kept from an earlier failed boot (@failed) is obsolete once an
    update is made from a working current build.
    """
    old = btrfs_root / "@clean.old"
    previous = btrfs_root / PREVIOUS_IMAGE
    older = btrfs_root / f"{PREVIOUS_IMAGE}.old"
    if rotate and old.exists():
        if previous.exists():
            run_cmd(f"mv {previous} {older}")
        run_cmd(f"mv {old} {previous}")
        _delete_subvolume(older)
        _delete_subvolume(btrfs_root / "@failed")
    else:
        _delete_subvolume(old)


def _delete_subvolume(subvolume: Path) -> None:
    if subvolume.exists():
        run_cmd(f"btrfs subvolume delete -R -c {subvolume}")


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

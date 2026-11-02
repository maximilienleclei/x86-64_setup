"""Stage builds off the ESP, then publish one boot release with rollback.

This protects command failures and interrupted builds. FAT and Btrfs cannot be
committed atomically together; a power loss during final publication may require
restoring the retained backup and @clean.old from a live USB.
"""
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from util.misc import get_partition
from util.shell import run_cmd

BACKUP_NAME = ".arch-setup-boot-backup"


def validate_boot(build: Path) -> None:
    """Reject missing images and kernel/initramfs/module version mismatches."""
    boot = build / "boot"
    entry = (boot / "loader/entries/arch.conf").read_text()
    images = {}
    for line in entry.splitlines():
        fields = line.split()
        if fields and fields[0] in ("linux", "initrd"):
            if len(fields) != 2:
                raise RuntimeError("Malformed boot image reference")
            relative = Path(fields[1].lstrip("/"))
            if ".." in relative.parts:
                raise RuntimeError("Boot image escapes /boot")
            image = boot / relative
            if image.is_symlink() or not image.is_file() or image.stat().st_size == 0:
                raise RuntimeError(f"Missing or empty boot image: {image}")
            images.setdefault(fields[0], []).append(image)
    if len(images.get("linux", [])) != 1 or not images.get("initrd"):
        raise RuntimeError("Boot entry requires one kernel and an initramfs")
    kernel = images["linux"][0]
    versions = [module.name for module in (build / "usr/lib/modules").iterdir()
                if (module / "vmlinuz").is_file()
                and (module / "vmlinuz").read_bytes() == kernel.read_bytes()]
    if len(versions) != 1:
        raise RuntimeError("Kernel does not match the installed module tree")
    initramfs = next((image for image in images["initrd"]
                      if image.name.startswith("initramfs-")), None)
    if initramfs is None:
        raise RuntimeError("Missing initramfs reference")
    analysis = subprocess.check_output(["lsinitcpio", "-a", str(initramfs)], text=True)
    if not re.search(r"Kernel:\s*" + re.escape(versions[0]) + r"\s", analysis):
        raise RuntimeError("Initramfs and installed kernel versions differ")
    listing = subprocess.check_output(["lsinitcpio", str(initramfs)], text=True)
    for hook in ("encrypt", "impermanence", "bootlog"):
        if f"hooks/{hook}" not in listing.splitlines():
            raise RuntimeError(f"Initramfs is missing {hook}")
    loader = build / "usr/lib/systemd/boot/efi/systemd-bootx64.efi"
    if not loader.is_file() or loader.stat().st_size == 0:
        raise RuntimeError("Missing systemd-boot EFI executable")
    if not (boot / "loader/loader.conf").is_file():
        raise RuntimeError("Missing loader configuration")


def _replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".arch-setup-new")
    try:
        shutil.copyfile(source, temporary)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _copy_tree(source: Path, destination: Path) -> None:
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise RuntimeError(f"Unexpected symlink in boot files: {path}")
        if path.is_file():
            _replace_file(path, destination / path.relative_to(source))


def _restore_tree(backup: Path, esp: Path) -> None:
    _copy_tree(backup, esp)
    for path in sorted(esp.rglob("*"), reverse=True):
        previous = backup / path.relative_to(esp)
        if path.is_file() and not previous.exists():
            path.unlink()
        elif path.is_dir() and not previous.exists() and not any(path.iterdir()):
            path.rmdir()
    os.sync()


@contextmanager
def boot_files_transaction(build: Path, esp: Path, backup: Path):
    """Keep an on-disk rollback copy until both boot and root are committed."""
    validate_boot(build)
    if backup.exists():
        raise RuntimeError(f"Unfinished publication; recover {backup} before updating")
    required = sum(path.stat().st_size for path in (build / "boot").rglob("*")
                   if path.is_file())
    if shutil.disk_usage(esp).free < required + 4 * 1024 * 1024:
        raise RuntimeError("Insufficient free EFI space; working boot files preserved")
    # If backup creation fails, the ESP has not been changed. Retain the partial
    # backup for inspection and refuse to silently reuse it on the next update.
    shutil.copytree(esp, backup)
    os.sync()
    state = backup.with_name(backup.name + ".state")
    state.write_text("prepared\n")
    os.sync()
    try:
        _copy_tree(build / "boot", esp)
        loader = build / "usr/lib/systemd/boot/efi/systemd-bootx64.efi"
        for relative in ("EFI/systemd/systemd-bootx64.efi", "EFI/BOOT/BOOTX64.EFI"):
            _replace_file(loader, esp / relative)
        # Remove only images owned by the previous Arch entry. Other loader
        # entries may reference their own vmlinuz/initramfs files.
        previous_entry = backup / "loader/entries/arch.conf"
        if previous_entry.is_file():
            for line in previous_entry.read_text().splitlines():
                fields = line.split()
                if len(fields) == 2 and fields[0] in ("linux", "initrd"):
                    relative = Path(fields[1].lstrip("/"))
                    if ".." in relative.parts:
                        raise RuntimeError("Previous boot entry escapes the ESP")
                    old = esp / relative
                    if old.is_file() and not (build / "boot" / relative).exists():
                        old.unlink()
        os.sync()
        yield
        os.sync()
        state.write_text("committed\n")
        os.sync()
    except BaseException:
        _restore_tree(backup, esp)
        # Keep the backup on errors, including failure during root promotion.
        raise
    else:
        # The root and boot files are committed. Failure to remove the
        # temporary backup must not roll back only one half of the system.
        try:
            shutil.rmtree(backup)
            state.unlink()
        except OSError:
            logging.getLogger(__name__).exception(
                "Boot publication succeeded; remove leftover backup %s before the next update", backup
            )


@contextmanager
def boot_transaction(btrfs_root: Path, main_disk: str):
    build = btrfs_root / "@build"
    backup = btrfs_root / BACKUP_NAME
    # Never use TemporaryDirectory for a mountpoint: automatic rmtree after
    # a failed unmount would delete the real boot partition's contents.
    esp = Path(tempfile.mkdtemp(prefix="arch-setup-esp-", dir="/mnt"))
    run_cmd(f"mount {shlex.quote(get_partition(main_disk, 1))} {shlex.quote(str(esp))}")
    try:
        with boot_files_transaction(build, esp, backup):
            _ensure_firmware_entry(main_disk)
            yield
    finally:
        result = run_cmd(f"umount {shlex.quote(str(esp))}",
                         exit_on_non_zero_returncode=False)
        if result.returncode == 0:
            esp.rmdir()
        else:
            logging.getLogger(__name__).error(
                "EFI unmount failed; leaving mountpoint %s intact", esp
            )


def _ensure_firmware_entry(main_disk: str) -> None:
    """Register the published loader only if this ESP has no active entry."""
    partuuid = subprocess.check_output(
        ["blkid", "-s", "PARTUUID", "-o", "value", get_partition(main_disk, 1)],
        text=True,
    ).strip().lower()
    if not partuuid:
        raise RuntimeError("Cannot identify ESP for firmware registration")
    entries = subprocess.check_output(["efibootmgr", "-v"], text=True).lower()
    loader = r"\EFI\systemd\systemd-bootx64.efi"
    if any(re.match(r"boot[0-9a-f]{4}\*", line)
           and partuuid in line and loader.lower() in line
           for line in entries.splitlines()):
        return
    run_cmd(f"efibootmgr --create --disk {shlex.quote(main_disk)} --part 1 "
            f"--label 'Linux Boot Manager' --loader {shlex.quote(loader)}")

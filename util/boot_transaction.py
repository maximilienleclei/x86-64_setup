"""Stage builds off the ESP, then publish one boot release with rollback.

This protects command failures and interrupted builds. FAT and Btrfs cannot be
committed atomically together; a power loss during final publication may require
restoring the retained backup and @clean.old from a live USB.

The ESP holds two boot menu entries after an update, three on a host with the EAC kernel:

* ``loader/entries/arch.conf``: "Arch", the image just built (``@clean``).
  It is first in the menu and the default.
* ``loader/entries/arch-previous.conf``: "Arch (previous build)", the kernel,
  initramfs and options of the entry it replaces, copied to ``/arch-previous``
  and pointed at the ``@clean.previous`` image. build/z_cleanup.py decides
  whether the old image becomes the previous build (``rotate_previous``).
* ``loader/entries/arch-eac.conf``: "Arch (Easy Anti-Cheat)", the image just built
  with the EAC kernel (build/s_sign_boot_files.py). Gone with the build that has none.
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
ENTRY = Path("loader/entries/arch.conf")
PREVIOUS_ENTRY = Path("loader/entries/arch-previous.conf")
EAC_ENTRY = Path("loader/entries/arch-eac.conf")
PREVIOUS_DIR = Path("arch-previous")
PREVIOUS_IMAGE = "@clean.previous"
# systemd-boot lists entries by ascending sort-key: the current build first.
SORT_KEY = "arch-1-current"
PREVIOUS_SORT_KEY = "arch-2-previous"


def validate_boot(build: Path) -> None:
    """Reject missing images and kernel/initramfs/module version mismatches."""
    boot = build / "boot"
    _validate_entry(build, ENTRY)
    if (boot / EAC_ENTRY).is_file():
        _validate_entry(build, EAC_ENTRY)
    loader = _loader(build)
    if not loader.is_file() or loader.stat().st_size == 0:
        raise RuntimeError("Missing systemd-boot EFI executable")
    if not (boot / "loader/loader.conf").is_file():
        raise RuntimeError("Missing loader configuration")


def _loader(build: Path) -> Path:
    """systemd-boot as the build has it: the signed one of a host set up for Secure Boot."""
    loader = build / "usr/lib/systemd/boot/efi/systemd-bootx64.efi"
    signed = loader.with_name(loader.name + ".signed")
    return signed if signed.is_file() else loader


def _validate_entry(build: Path, entry_file: Path) -> None:
    boot = build / "boot"
    entry = (boot / entry_file).read_text()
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


def _replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".x86-64-setup-new")
    try:
        shutil.copyfile(source, temporary)
        with temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _replace_text(text: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".x86-64-setup-new")
    try:
        with temporary.open("w") as stream:
            stream.write(text)
            stream.flush()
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


def _entry_images(entry_text: str) -> list[Path]:
    """Paths (relative to the ESP) of the kernel and initrd lines of an entry."""
    images = []
    for line in entry_text.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] in ("linux", "initrd"):
            relative = Path(fields[1].lstrip("/"))
            if ".." in relative.parts:
                raise RuntimeError("Boot entry escapes the ESP")
            images.append(relative)
    return images


def previous_entry_text(entry_text: str) -> str:
    """Turn the entry of the running build into the "previous build" entry.

    Same kernel, initrds and options, with the images read from
    ``/arch-previous`` and the root restored from ``@clean.previous``.
    """
    lines = []
    has_options = False
    for line in entry_text.splitlines():
        fields = line.split(None, 1)
        key = fields[0] if fields else ""
        value = fields[1].strip() if len(fields) == 2 else ""
        if key == "title":
            lines.append("title   Arch (previous build)")
        elif key in ("linux", "initrd"):
            name = Path(value.lstrip("/")).name
            lines.append(f"{key:<7} /{PREVIOUS_DIR}/{name}")
        elif key == "options":
            words = [word for word in value.split()
                     if not word.startswith("impermanence_source=")]
            words.append(f"impermanence_source={PREVIOUS_IMAGE}")
            lines.append("options " + " ".join(words))
            has_options = True
        elif key == "sort-key":
            continue
        else:
            lines.append(line)
    if not has_options:
        raise RuntimeError("Previous boot entry has no options line")
    lines.append(f"sort-key {PREVIOUS_SORT_KEY}")
    return "\n".join(lines) + "\n"


def _previous_build_size(esp: Path) -> int:
    entry = esp / ENTRY
    if not entry.is_file():
        return 0
    return sum((esp / image).stat().st_size
               for image in _entry_images(entry.read_text())
               if (esp / image).is_file())


def _remove_previous_build(esp: Path) -> None:
    (esp / PREVIOUS_ENTRY).unlink(missing_ok=True)
    directory = esp / PREVIOUS_DIR
    if directory.is_dir():
        shutil.rmtree(directory)


def _publish_previous_build(backup: Path, esp: Path) -> None:
    """Keep the boot files of the build being replaced as a second entry.

    Everything is read from ``backup``, the untouched copy of the ESP, so it
    does not matter that the new build overwrites files of the same name.
    """
    _remove_previous_build(esp)
    entry = backup / ENTRY
    if not entry.is_file():
        return
    entry_text = entry.read_text()
    for image in _entry_images(entry_text):
        source = backup / image
        if source.is_symlink() or not source.is_file() or source.stat().st_size == 0:
            raise RuntimeError(f"Previous boot image is missing: {image}")
        _replace_file(source, esp / PREVIOUS_DIR / image.name)
    _replace_text(previous_entry_text(entry_text), esp / PREVIOUS_ENTRY)


@contextmanager
def boot_files_transaction(build: Path, esp: Path, backup: Path,
                           rotate_previous: bool = False,
                           keep_previous: bool = False):
    """Keep an on-disk rollback copy until both boot and root are committed.

    ``rotate_previous``: the build being replaced becomes the "previous
    build" entry. Otherwise an existing previous-build entry is left alone if
    ``keep_previous`` (its image still exists) and removed if not.
    """
    validate_boot(build)
    if backup.exists():
        raise RuntimeError(f"Unfinished publication; recover {backup} before updating")
    required = sum(path.stat().st_size for path in (build / "boot").rglob("*")
                   if path.is_file())
    if rotate_previous:
        required += _previous_build_size(esp)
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
        if rotate_previous:
            _publish_previous_build(backup, esp)
        elif not keep_previous:
            _remove_previous_build(esp)
        _copy_tree(build / "boot", esp)
        loader = _loader(build)
        for relative in ("EFI/systemd/systemd-bootx64.efi", "EFI/BOOT/BOOTX64.EFI"):
            _replace_file(loader, esp / relative)
        # Remove only images owned by the replaced build's entries. Other loader
        # entries may reference their own vmlinuz/initramfs files.
        for replaced in (ENTRY, EAC_ENTRY):
            if not (backup / replaced).is_file():
                continue
            for relative in _entry_images((backup / replaced).read_text()):
                if not (build / "boot" / relative).exists():
                    (esp / relative).unlink(missing_ok=True)
        if not (build / "boot" / EAC_ENTRY).exists():
            (esp / EAC_ENTRY).unlink(missing_ok=True)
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
def boot_transaction(btrfs_root: Path, main_disk: str, rotate_previous: bool = False):
    build = btrfs_root / "@build"
    backup = btrfs_root / BACKUP_NAME
    # Never use TemporaryDirectory for a mountpoint: automatic rmtree after
    # a failed unmount would delete the real boot partition's contents.
    esp = Path(tempfile.mkdtemp(prefix="x86-64-setup-esp-", dir="/mnt"))
    run_cmd(f"mount {shlex.quote(get_partition(main_disk, 1))} {shlex.quote(str(esp))}")
    try:
        with boot_files_transaction(
            build, esp, backup,
            rotate_previous=rotate_previous,
            keep_previous=(btrfs_root / PREVIOUS_IMAGE).exists(),
        ):
            _ensure_firmware_entry(main_disk)
            yield
    finally:
        result = run_cmd(f"umount {shlex.quote(str(esp))}",
                         check=False)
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

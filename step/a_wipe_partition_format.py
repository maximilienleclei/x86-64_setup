import getpass
import logging
import os
import shlex
import subprocess
import tempfile
from util.shell import run_cmd
from util.misc import get_partition

logger = logging.getLogger(__name__)


def resolve_main_partition_name(
    main_disk: str, configured_name: str | None
) -> str | None:
    """Resolve a host-specific GPT name template using the disk's capacity."""
    if configured_name is None or "{size_gb}" not in configured_name:
        return configured_name

    try:
        result = subprocess.run(
            ["blockdev", "--getsize64", main_disk],
            capture_output=True,
            check=True,
            text=True,
        )
        size_bytes = int(result.stdout.strip())
        size_gb = round(size_bytes / 1_000_000_000)
        return configured_name.format(size_gb=size_gb)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            f"Could not resolve main partition name for {main_disk}"
        ) from error


def a_wipe_partition_format(
    main_disk: str, main_partition_name: str | None = None
) -> None:
    """Wipe disk, create partitions, format, and setup LUKS encryption."""
    run_cmd(f"wipefs -af {main_disk}")
    _partition(main_disk, main_partition_name)
    run_cmd(f"mkfs.fat -F 32 {get_partition(main_disk, 1)}")
    _setup_luks(main_disk)
    run_cmd("mkfs.btrfs /dev/mapper/root")


def _partition(main_disk: str, main_partition_name: str | None = None) -> None:
    """Create GPT partition table with EFI and system partitions."""
    run_cmd(f"parted -s {main_disk} mklabel gpt")
    run_cmd(f"parted -s {main_disk} mkpart primary fat32 1MiB 2GiB")
    # Mark partition 1 as an EFI System Partition, not generic Microsoft data.
    # Without this, bootctl reports a non-ESP and firmware/NVRAM handling is
    # unreliable even though the partition contains a FAT filesystem.
    run_cmd(f"parted -s {main_disk} set 1 esp on")
    run_cmd(f"parted -s {main_disk} mkpart primary btrfs 2GiB 100%")
    if main_partition_name:
        _set_partition_name(main_disk, main_partition_name)
    # Wait for kernel to recognize new partitions and for udev to create device symlinks
    run_cmd(f"partprobe {main_disk}")
    run_cmd("udevadm settle")


def configure_main_partition_name(main_disk: str, main_partition_name: str) -> None:
    """Apply the configured GPT name to partition 2 on an existing install."""
    _set_partition_name(main_disk, main_partition_name)
    run_cmd(f"partprobe {main_disk}")
    run_cmd("udevadm settle")


def _set_partition_name(main_disk: str, main_partition_name: str) -> None:
    """Set partition 2's GPT name without changing its type or contents."""
    run_cmd(
        f"parted -s {shlex.quote(main_disk)} name 2 "
        f"{shlex.quote(main_partition_name)}"
    )


def _setup_luks(main_disk: str) -> None:
    """Setup LUKS2 encryption on the system partition."""
    system_partition = get_partition(main_disk, 2)

    passphrase1 = getpass.getpass("Enter LUKS passphrase: ")
    passphrase2 = getpass.getpass("Confirm LUKS passphrase: ")
    if passphrase1 != passphrase2:
        logger.error("Passphrases do not match")
        exit(1)

    tmpkey = None
    try:
        tmpkey = tempfile.NamedTemporaryFile(mode='w', delete=False)
        os.chmod(tmpkey.name, 0o600)
        tmpkey.write(passphrase1)
        tmpkey.close()
        run_cmd(f"cryptsetup luksFormat --type luks2 --batch-mode --key-file {tmpkey.name} {system_partition}")
        run_cmd(f"cryptsetup open --allow-discards --key-file {tmpkey.name} {system_partition} root")
    finally:
        if tmpkey and os.path.exists(tmpkey.name):
            os.unlink(tmpkey.name)

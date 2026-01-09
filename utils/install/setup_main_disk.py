import logging
import getpass
import tempfile
import os
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def setup_main_disk(disk: str):
    wipe_disk(disk)
    partition_disk(disk)
    format_boot_partition(disk)
    setup_luks(disk)
    format_btrfs(disk)


def wipe_disk(disk: str):
    run_cmd(f"wipefs -af {disk}")


def partition_disk(disk: str):
    run_cmd(f"parted -s {disk} mklabel gpt")
    run_cmd(f"parted -s {disk} mkpart primary fat32 1MiB 2GiB")
    run_cmd(f"parted -s {disk} mkpart primary btrfs 2GiB 100%")


def format_boot_partition(disk: str):
    boot_partition = f"{disk}p1"
    run_cmd(f"mkfs.fat -F 32 {boot_partition}")


def setup_luks(disk: str):
    system_partition = f"{disk}p2"
    passphrase1 = getpass.getpass("Enter LUKS passphrase: ")
    passphrase2 = getpass.getpass("Confirm LUKS passphrase: ")
    if passphrase1 != passphrase2:
        logger.error("Passphrases do not match")
        exit(1)

    # Use temporary key file to prevent password exposure in process list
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


def format_btrfs(disk: str):
    run_cmd("mkfs.btrfs /dev/mapper/root")

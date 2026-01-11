import logging
import getpass
import tempfile
import os
from utils.shell import run_cmd
from utils.misc import get_partition

logger = logging.getLogger(__name__)


def a_wipe_partition_format(main_disk: str):
    run_cmd(f"wipefs -af {main_disk}") # Wipe disk
    partition(main_disk)
    run_cmd(f"mkfs.fat -F 32 {get_partition(main_disk, 1)}") # Format boot partition
    setup_luks(main_disk)
    run_cmd("mkfs.btrfs /dev/mapper/root") # Format OS partition


def partition(main_disk: str):
    run_cmd(f"parted -s {main_disk} mklabel gpt")
    run_cmd(f"parted -s {main_disk} mkpart primary fat32 1MiB 2GiB")
    run_cmd(f"parted -s {main_disk} mkpart primary btrfs 2GiB 100%")
    # Wait for kernel to recognize new partitions and for udev to create device symlinks
    run_cmd(f"partprobe {main_disk}")
    run_cmd("udevadm settle")


def setup_luks(main_disk: str):
    system_partition = get_partition(main_disk, 2)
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

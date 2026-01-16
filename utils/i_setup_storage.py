import logging
from typing import TYPE_CHECKING
from utils.shell import run_cmd

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig, FolderStorageConfig

logger = logging.getLogger(__name__)


def i_setup_storage(storage_list: list, username: str):
    """
    Creates mount point directories and sets up auto-mounting for volumes.
    All mount points are owned by the user for home-like access.
    """
    from config.config import VolumeStorageConfig

    for storage in storage_list:
        # Create mount point directory
        run_cmd(f"mkdir -p {storage.mount_point}")

        # Set ownership to user for home-like access
        run_cmd(f"chown {username}:{username} {storage.mount_point}")

        # If it's a volume, add to fstab with auto-mount support
        if isinstance(storage, VolumeStorageConfig):
            # nofail: don't fail boot if device is missing
            # x-systemd.automount: mount on-demand when accessed
            # x-systemd.device-timeout=1: fail quickly if device not present
            mount_options = f"defaults,nofail,x-systemd.automount,x-systemd.device-timeout=1"

            fstab_entry = f"{storage.path} {storage.mount_point} {storage.filesystem} {mount_options} 0 2"
            run_cmd(f"echo '{fstab_entry}' >> /mnt/build/etc/fstab")

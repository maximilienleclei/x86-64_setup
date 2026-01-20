import logging
from typing import TYPE_CHECKING
from utils.shell import run_cmd

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

logger = logging.getLogger(__name__)


def j_setup_storage(volume_storage: list, storage_letter: str | None, username: str):
    """
    Creates mount point directories and sets up auto-mounting for volumes.
    All mount points are owned by the user for home-like access.
    """
    storage_mount_points = []
    usb_devices = []  # Track USB devices for udev rules

    # Handle @storage subvolume mount if storage_letter is set
    if storage_letter:
        mount_point = f"/home/{username}/Storage/{storage_letter}"
        run_cmd(f"arch-chroot /mnt/build mkdir -p {mount_point}")
        run_cmd(f"arch-chroot /mnt/build chown {username}:{username} {mount_point}")
        storage_mount_points.append(mount_point)

        # Add fstab entry for @storage subvolume
        mount_options = "compress=zstd:1,discard=async,noatime,subvol=@storage"
        fstab_entry = f"/dev/mapper/root {mount_point} btrfs {mount_options} 0 0"
        run_cmd(f"echo '{fstab_entry}' >> /mnt/build/etc/fstab")

    for storage in volume_storage:
        # Expand ~ to /home/username for use in commands and fstab
        # Only replace ~ at the start of the path, not in labels like "63~2TB-USB-SSD"
        if storage.mount_point.startswith("~/"):
            mount_point = storage.mount_point.replace("~/", f"/home/{username}/", 1)
        else:
            mount_point = storage.mount_point

        # Create mount point directory inside chroot (user exists there, not on host)
        run_cmd(f"arch-chroot /mnt/build mkdir -p {mount_point}")

        # Set ownership to user for home-like access (must run in chroot where user exists)
        run_cmd(f"arch-chroot /mnt/build chown {username}:{username} {mount_point}")

        storage_mount_points.append(mount_point)

        # Add to fstab
        # nofail: don't fail boot if device is missing
        # x-systemd.device-timeout=1: fail quickly if device not present
        # x-systemd.unmount-timeout=5: don't wait 90s during shutdown if busy
        base_options = "nofail,x-systemd.device-timeout=1,x-systemd.unmount-timeout=5"

        if storage.mount_options:
            mount_options = f"{storage.mount_options},{base_options}"
        else:
            mount_options = f"defaults,{base_options}"

        fstab_entry = f"{storage.path} {mount_point} {storage.filesystem} {mount_options} 0 2"
        run_cmd(f"echo '{fstab_entry}' >> /mnt/build/etc/fstab")

        # Track USB devices for udev rules (devices with /dev/disk/by-id/usb- paths)
        if storage.path.startswith("/dev/disk/by-id/usb-"):
            # Extract serial from path like: /dev/disk/by-id/usb-SanDisk_Portable_SSD_323431324337343032373832-0:0-part1
            serial = storage.path.replace("/dev/disk/by-id/usb-", "").replace("-part1", "")
            mount_unit = mount_point.replace("/", "-")[1:] + ".mount"
            usb_devices.append((serial, mount_unit))

    # Create systemd service to fix ownership after boot
    if storage_mount_points:
        mount_points_str = " ".join(storage_mount_points)
        service_content = f"""[Unit]
Description=Fix storage directory ownership
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/bin/chown {username}:{username} {mount_points_str}
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""
        # Write service file
        service_path = "/mnt/build/etc/systemd/system/fix-storage-ownership.service"
        run_cmd(f"cat > {service_path} << 'EOF'\n{service_content}EOF")

        # Enable the service to run on boot
        run_cmd("arch-chroot /mnt/build systemctl enable fix-storage-ownership.service")

    # Create udev rules to auto-mount USB devices on insertion
    if usb_devices:
        udev_rules = "# Auto-mount USB storage devices on insertion\n"
        for serial, mount_unit in usb_devices:
            udev_rules += f'ACTION=="add", SUBSYSTEM=="block", ENV{{ID_FS_UUID}}=="*", ENV{{ID_SERIAL}}=="{serial}", ENV{{DEVTYPE}}=="partition", RUN+="/usr/bin/systemctl start {mount_unit}"\n'

        # Write udev rules file
        udev_path = "/mnt/build/etc/udev/rules.d/99-usb-automount.rules"
        run_cmd(f"cat > {udev_path} << 'EOF'\n{udev_rules}EOF")

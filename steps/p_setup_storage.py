import logging
from typing import TYPE_CHECKING
from utils.shell import run_cmd, chroot, write_file, build_path

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

logger = logging.getLogger(__name__)


def p_setup_storage(volume_storage: list["VolumeStorageConfig"], storage_letter: str | None, username: str) -> None:
    """
    Creates mount point directories and sets up auto-mounting for volumes.
    All mount points are owned by the user for home-like access.
    """
    storage_mount_points: list[str] = []
    usb_devices: list[tuple[str, str, str]] = []

    # Handle @storage subvolume mount if storage_letter is set
    if storage_letter:
        mount_point = f"/home/{username}/local/storage/{storage_letter}"
        chroot(f"mkdir -p {mount_point}")
        chroot(f"chown {username}:{username} {mount_point}")
        storage_mount_points.append(mount_point)

        # Add fstab entry for @storage subvolume
        persist_dep = "x-systemd.requires=mount-persisting-dirs.service"
        mount_options = f"compress=zstd:1,discard=async,noatime,subvol=@storage,{persist_dep}"
        fstab_entry = f"/dev/mapper/root {mount_point} btrfs {mount_options} 0 0\n"
        _append_to_fstab(fstab_entry)

    for storage in volume_storage:
        mount_point = _expand_mount_point(storage.mount_point, username)

        chroot(f"mkdir -p {mount_point}")
        chroot(f"chown {username}:{username} {mount_point}")
        storage_mount_points.append(mount_point)

        # Build mount options
        # x-systemd.requires ensures storage mounts wait for persist bind mount service
        is_usb = storage.path.startswith("/dev/disk/by-id/usb-")
        persist_dep = "x-systemd.requires=mount-persisting-dirs.service"
        base_options = f"nofail,x-systemd.device-timeout=10,x-systemd.unmount-timeout=5,{persist_dep}"
        if is_usb:
            base_options += ",noauto"
        if storage.mount_options:
            mount_options = f"{storage.mount_options},{base_options}"
        else:
            mount_options = f"defaults,{base_options}"

        fstab_entry = f"{storage.path} {mount_point} {storage.filesystem} {mount_options} 0 0\n"
        _append_to_fstab(fstab_entry)

        # Track USB devices for udev rules
        if storage.path.startswith("/dev/disk/by-id/usb-"):
            serial = storage.path.replace("/dev/disk/by-id/usb-", "").replace("-part1", "")
            usb_devices.append((serial, storage.label, mount_point))

    _create_ownership_service(storage_mount_points, username)
    _create_usb_udev_rules(usb_devices)
    _create_usb_boot_mount_service(usb_devices)
    _configure_udisks2()


def _expand_mount_point(mount_point: str, username: str) -> str:
    """Expand ~ to /home/username at the start of the path."""
    if mount_point.startswith("~/"):
        return mount_point.replace("~/", f"/home/{username}/", 1)
    return mount_point


def _append_to_fstab(entry: str) -> None:
    """Append an entry to /etc/fstab."""
    fstab_path = build_path("/etc/fstab")
    with open(fstab_path, "a") as f:
        f.write(entry)
    logger.info(f"\033[92m✓\033[0m appended to fstab: {entry.strip()}")


def _create_ownership_service(mount_points: list[str], username: str) -> None:
    """Create systemd service to fix ownership after boot."""
    if not mount_points:
        return

    chown_cmds = " ".join(f"chown {username}:{username} {mp} 2>/dev/null;" for mp in mount_points)

    service_content = f"""[Unit]
Description=Fix storage directory ownership
After=local-fs.target

[Service]
Type=oneshot
ExecStart=/bin/bash -c '{chown_cmds}'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""

    service_path = build_path("/etc/systemd/system/fix-storage-ownership.service")
    write_file(service_path, service_content)
    chroot("systemctl enable fix-storage-ownership.service")


def _create_usb_udev_rules(usb_devices: list[tuple[str, str, str]]) -> None:
    """Create udev rules and mount services for USB auto-mount.

    Uses SYSTEMD_WANTS to trigger a simple mount service per drive,
    avoiding the blockdev@ dependency issues with fstab-generated units.
    """
    if not usb_devices:
        return

    rules = "# Auto-mount USB storage devices on insertion\n"
    for serial, label, mount_point in usb_devices:
        service = f"mount-usb-{label}.service"
        rules += f'ACTION=="add", SUBSYSTEM=="block", ENV{{ID_FS_UUID}}=="*", ENV{{ID_SERIAL}}=="{serial}", ENV{{DEVTYPE}}=="partition", TAG+="systemd", ENV{{SYSTEMD_WANTS}}="{service}"\n'

        service_content = f"""[Unit]
Description=Mount USB storage {label}

[Service]
Type=oneshot
ExecStart=/bin/mount {mount_point}
"""
        service_path = build_path(f"/etc/systemd/system/{service}")
        write_file(service_path, service_content)

    udev_path = build_path("/etc/udev/rules.d/99-usb-automount.rules")
    write_file(udev_path, rules)


def _create_usb_boot_mount_service(usb_devices: list[tuple[str, str, str]]) -> None:
    """Create systemd service to mount USB drives already connected at boot.

    Udev add events fire before fstab-generator creates mount units,
    so drives present at boot miss auto-mount. This service picks
    them up once the system is ready.
    """
    if not usb_devices:
        return

    mount_cmds = " ".join(
        f"mount {mp} 2>/dev/null;" for _, _, mp in usb_devices
    )

    service_content = f"""[Unit]
Description=Mount USB storage devices present at boot
After=local-fs.target mount-persisting-dirs.service

[Service]
Type=oneshot
ExecStart=/bin/bash -c '{mount_cmds}'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""

    service_path = build_path("/etc/systemd/system/mount-usb-storage-at-boot.service")
    write_file(service_path, service_content)
    chroot("systemctl enable mount-usb-storage-at-boot.service")


def _configure_udisks2() -> None:
    """Configure udisks2 to not power off USB drives on eject.

    Prevents ejecting one drive from disconnecting other drives
    on the same USB hub/controller. The drive will unmount but
    stay powered - safe to physically remove after unmount.
    """
    # Udev rule to disable power-off for USB storage devices
    rule = '# Disable power-off on eject for USB drives (prevents hub-sharing issues)\n'
    rule += 'SUBSYSTEM=="block", ENV{ID_BUS}=="usb", ENV{UDISKS_CAN_POWER_OFF}="0"\n'

    rule_path = build_path("/etc/udev/rules.d/99-usb-no-poweroff.rules")
    write_file(rule_path, rule)

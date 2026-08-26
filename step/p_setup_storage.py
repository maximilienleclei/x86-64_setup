import logging
from typing import TYPE_CHECKING

from config.config import storage_mount_path
from util.shell import chroot, write_file, build_path

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

logger = logging.getLogger(__name__)


def p_setup_storage(
    volume_storage: list["VolumeStorageConfig"],
    main_disk_name: str,
    username: str,
) -> None:
    """Mount configured volumes using names derived from their device paths."""
    storage_mount_points: list[str] = []
    usb_devices: list[tuple[str, str, str]] = []

    # Mount the @storage subvolume using the raw main-disk identifier.
    mount_point = storage_mount_path(username, main_disk_name)
    chroot(f"mkdir -p {mount_point}")
    chroot(f"chown {username}:{username} {mount_point}")
    storage_mount_points.append(mount_point)

    persist_dep = "x-systemd.requires=mount-persisting-dirs.service"
    mount_options = f"compress=zstd:1,discard=async,noatime,subvol=@storage,{persist_dep}"
    _append_to_fstab(f"/dev/mapper/root {mount_point} btrfs {mount_options} 0 0\n")

    for storage in volume_storage:
        mount_point = _expand_mount_point(storage.mount_point, username)

        chroot(f"mkdir -p {mount_point}")
        chroot(f"chown {username}:{username} {mount_point}")
        storage_mount_points.append(mount_point)

        # x-systemd.requires ensures storage mounts wait for persist bind mounts.
        is_usb = storage.path.startswith("/dev/disk/by-id/usb-")
        base_options = (
            "nofail,x-systemd.device-timeout=10,x-systemd.unmount-timeout=5,"
            f"{persist_dep}"
        )
        if is_usb:
            base_options += ",noauto"
        mount_options = (
            f"{storage.mount_options},{base_options}"
            if storage.mount_options
            else f"defaults,{base_options}"
        )
        _append_to_fstab(
            f"{storage.path} {mount_point} {storage.filesystem} {mount_options} 0 0\n"
        )

        if is_usb:
            serial = storage.path.replace("/dev/disk/by-id/usb-", "").replace("-part1", "")
            usb_devices.append((serial, storage.raw_name, mount_point))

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

    chown_cmds = " ".join(
        f"chown {username}:{username} {mount_point} 2>/dev/null;"
        for mount_point in mount_points
    )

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
    """Create udev rules and mount services for configured USB volumes."""
    if not usb_devices:
        return

    rules = "# Auto-mount configured USB storage devices on insertion\n"
    for serial, raw_name, mount_point in usb_devices:
        service = f"mount-usb-{raw_name}.service"
        rules += (
            'ACTION=="add", SUBSYSTEM=="block", ENV{ID_FS_UUID}=="*", '
            f'ENV{{ID_SERIAL}}=="{serial}", ENV{{DEVTYPE}}=="partition", '
            f'TAG+="systemd", ENV{{SYSTEMD_WANTS}}="{service}"\n'
        )

        service_content = f"""[Unit]
Description=Mount USB storage {raw_name}

[Service]
Type=oneshot
ExecStart=/bin/mount {mount_point}
"""
        write_file(build_path(f"/etc/systemd/system/{service}"), service_content)

    write_file(build_path("/etc/udev/rules.d/99-usb-automount.rules"), rules)


def _create_usb_boot_mount_service(usb_devices: list[tuple[str, str, str]]) -> None:
    """Mount configured USB volumes that were already connected at boot."""
    if not usb_devices:
        return

    mount_cmds = " ".join(
        f"mount {mount_point} 2>/dev/null;"
        for _, _, mount_point in usb_devices
    )

    service_content = f"""[Unit]
Description=Mount configured USB storage devices present at boot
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
    """Keep USB devices powered when they are ejected from the desktop."""
    rule = "# Disable power-off on eject for USB drives\n"
    rule += 'SUBSYSTEM=="block", ENV{ID_BUS}=="usb", ENV{UDISKS_CAN_POWER_OFF}="0"\n'
    write_file(build_path("/etc/udev/rules.d/99-usb-no-poweroff.rules"), rule)

import logging
from typing import TYPE_CHECKING

import os

from config.config import STORAGE_MOUNT_ROOT
from util.shell import build_path, chroot, copy_project_file, holds_only_folders, user_home, write_file

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

logger = logging.getLogger(__name__)


# Mounts a removable drive unless it is mounted already (config/system/storage/): its udev service and
# the at-boot one both run at boot
MOUNT_ONCE = "x86-64-setup-mount-once"


def p_setup_storage(
    volume_storage: list["VolumeStorageConfig"],
    username: str,
    proton_drive_on_drive: dict[str, str] | None = None,
) -> None:
    """Mount configured volumes using their configured storage names, then the Proton Drive folders
    kept on one of them at their place in the home (proton_drive_on_drive)."""
    storage_mount_points: list[str] = []
    removable_devices: list[tuple[str, str, str]] = []
    persist_dep = "x-systemd.requires=mount-persisting-dirs.service"
    _remove_former_drive_folders(username, {storage.directory_name for storage in volume_storage})

    for storage in volume_storage:
        mount_point = _expand_mount_point(storage.mount_point, username)

        chroot(f"mkdir -p {mount_point}")
        chroot(f"chown {username}:{username} {mount_point}")
        storage_mount_points.append(mount_point)

        # x-systemd.requires ensures storage mounts wait for persist bind mounts.
        is_usb = storage.path.startswith("/dev/disk/by-id/usb-")
        is_removable = storage.removable or is_usb
        base_options = (
            "nofail,x-systemd.device-timeout=10,x-systemd.unmount-timeout=5,"
            f"{persist_dep}"
        )
        if is_removable:
            base_options += ",noauto"
        mount_options = (
            f"{storage.mount_options},{base_options}"
            if storage.mount_options
            else f"defaults,{base_options}"
        )
        _append_to_fstab(
            f"{storage.path} {mount_point} {storage.filesystem} {mount_options} 0 0\n"
        )

        if is_removable:
            if storage.path.startswith("UUID="):
                match = f'ENV{{ID_FS_UUID}}=="{storage.path.removeprefix("UUID=")}"'
                service_name = storage.directory_name
            elif is_usb:
                match = _usb_partition_match(storage.path)
                service_name = storage.raw_name
            else:
                raise ValueError(
                    f"Removable storage path must use UUID= or a USB by-id path: {storage.path}"
                )
            removable_devices.append((match, service_name, mount_point))

    _mount_proton_drive_folders(proton_drive_on_drive or {}, storage_mount_points, username, persist_dep)
    _create_ownership_service(storage_mount_points, username)
    if removable_devices:
        copy_project_file("config/system/storage/x86-64-setup-mount-once",
                          build_path(f"/usr/local/bin/{MOUNT_ONCE}"), mode=0o755)
    _create_usb_udev_rules(removable_devices, username)
    _create_usb_boot_mount_service(removable_devices, username)
    _configure_udisks2()


def _fstab_path(path: str) -> str:
    """A path as an fstab field: blanks, "#" and backslashes as octal escapes (fstab(5))."""
    return "".join(f"\\{ord(c):03o}" if c in " \t\n#\\" else c for c in path)


def _mount_proton_drive_folders(
    on_drive: dict[str, str], storage_mount_points: list[str], username: str, persist_dep: str
) -> None:
    """Bind-mount each drive folder at its Proton Drive folder in the home (~/consume/...).

    After the persisted folders (~/consume is one) and the drive. With the drive missing the bind fails
    (nofail: the boot goes on) and the bare folder stays: the client leaves it out (PROTONDRIVE_MOUNTED).
    """
    home = f"/home/{username}"
    for proton_path, drive_folder in on_drive.items():
        source = _expand_mount_point(drive_folder, username)
        drive = next((m for m in storage_mount_points if source.startswith(f"{m}/")), None)
        if drive is None:
            raise ValueError(f"proton_drive_on_drive: {drive_folder} is on none of the configured drives")
        if proton_path.strip("/") != proton_path or ".." in proton_path.split("/"):
            raise ValueError(f"proton_drive_on_drive: {proton_path} must be a Proton Drive path (consume/...)")
        target = f"{home}/{proton_path}"
        options = f"bind,nofail,{persist_dep},x-systemd.requires-mounts-for={_fstab_path(drive)}"
        _append_to_fstab(f"{_fstab_path(source)} {_fstab_path(target)} none {options} 0 0\n")


def _remove_former_drive_folders(username: str, drives: set[str]) -> None:
    """Delete the folders of drives no longer configured here (a drive given away, the main disk's
    former @storage mount) from ~/mnt and from each app home's mnt, both persisted.

    Only a folder holding empty folders alone goes, deepest first with rmdir: a drive's files never.
    """
    home = user_home(username)
    roots = [home / STORAGE_MOUNT_ROOT, *sorted((home / "app").glob(f"*/{STORAGE_MOUNT_ROOT}"))]
    for root in roots:
        if root.is_symlink() or not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if folder.name in drives or not holds_only_folders(folder):
                continue
            try:
                for inner, _, _ in folder.walk(top_down=False):
                    os.rmdir(inner)
            except OSError as error:
                # Still mounted by the running system (its @storage mount until the next boot)
                logger.info(f"The former drive folder {folder} stays until a later build: {error}")
                continue
            logger.info(f"\033[92m✓\033[0m removed the former drive folder {folder}")


def _usb_partition_match(path: str) -> str:
    """Return the udev match of a USB by-id path: the disk's serial and the partition's number.

    The number keeps the disk's other partitions (Windows beside Linux) from mounting this one.
    """
    device = path.removeprefix("/dev/disk/by-id/usb-")
    serial, _, number = device.rpartition("-part")
    if not serial or not number.isdigit():
        return f'ENV{{ID_SERIAL}}=="{device}"'
    return f'ENV{{ID_SERIAL}}=="{serial}", ENV{{ID_PART_ENTRY_NUMBER}}=="{number}"'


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


def _create_usb_udev_rules(
    removable_devices: list[tuple[str, str, str]],
    username: str,
) -> None:
    """Create udev rules and mount services for removable volumes."""
    if not removable_devices:
        return

    rules = "# Auto-mount configured removable storage devices on insertion\n"
    for match, service_name, mount_point in removable_devices:
        service = f"mount-usb-{service_name}.service"
        rules += (
            'ACTION=="add", SUBSYSTEM=="block", '
            f'{match}, ENV{{DEVTYPE}}=="partition", '
            f'TAG+="systemd", ENV{{SYSTEMD_WANTS}}="{service}"\n'
        )

        service_content = f"""[Unit]
Description=Mount removable storage {service_name}

[Service]
Type=oneshot
ExecStart=/usr/local/bin/{MOUNT_ONCE} {mount_point}
ExecStartPost=/bin/chown {username}:{username} {mount_point}
"""
        write_file(build_path(f"/etc/systemd/system/{service}"), service_content)

    write_file(build_path("/etc/udev/rules.d/99-usb-automount.rules"), rules)


def _create_usb_boot_mount_service(
    removable_devices: list[tuple[str, str, str]],
    username: str,
) -> None:
    """Mount configured removable volumes that are already connected at boot."""
    if not removable_devices:
        return

    mount_cmds = " ".join(
        f"/usr/local/bin/{MOUNT_ONCE} {mount_point} 2>/dev/null || true; "
        f"chown {username}:{username} {mount_point} 2>/dev/null;"
        for _, _, mount_point in removable_devices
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
    # The drives mounted here are root's: without this, unmounting one from Dolphin asks
    # for an administrator's password (config/system/UDisks/).
    copy_project_file(
        "config/system/UDisks/50-x86-64-setup-drives.rules",
        build_path("/etc/polkit-1/rules.d/50-x86-64-setup-drives.rules"),
    )

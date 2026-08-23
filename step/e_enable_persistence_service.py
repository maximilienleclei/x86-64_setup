from step.kernel_policy import install_kernel_health_service
from util.shell import chroot, write_file, build_path


def e_enable_persistence_service() -> None:
    """
    Phase 2 of persistence setup: Enable systemd service.
    This runs AFTER d_setup_os_core because it requires systemd to be installed.
    """
    _install_persist_mount_service()
    _install_initramfs_log_capture_service()
    install_kernel_health_service()


def _install_persist_mount_service() -> None:
    """Create and enable the mount-persisting-dirs systemd service."""
    service_content = """[Unit]
Description=Mount persisting directories
DefaultDependencies=no
# Run after /persist is mounted but BEFORE local-fs.target completes.
# Storage drives in fstab mount as part of local-fs.target, so persist
# bind mounts must exist first to avoid being hidden under them.
After=persist.mount
Before=local-fs.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/mount-persisting-dirs.sh
RemainAfterExit=yes

[Install]
WantedBy=local-fs.target
"""

    service_path = build_path("/etc/systemd/system/mount-persisting-dirs.service")
    write_file(service_path, service_content)
    chroot("systemctl enable mount-persisting-dirs.service")


def _install_initramfs_log_capture_service() -> None:
    """Copy the initramfs trace into the persisted log directory after root mounts."""
    script_content = """#!/bin/bash
set -u

boot_id="$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown)"
source_log=/run/initramfs/init.log
target_log="/var/log/boot/boot-${boot_id}.initramfs-full.log"

if [ -r "$source_log" ]; then
    mkdir -p /var/log/boot
    cp "$source_log" "$target_log"
fi
"""
    script_path = build_path("/usr/local/bin/capture-initramfs-log.sh")
    write_file(script_path, script_content, mode=0o755)

    service_content = """[Unit]
Description=Persist the complete initramfs boot log
After=mount-persisting-dirs.service
Requires=mount-persisting-dirs.service
Before=local-fs.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/capture-initramfs-log.sh
RemainAfterExit=yes

[Install]
WantedBy=local-fs.target
"""
    service_path = build_path("/etc/systemd/system/capture-initramfs-log.service")
    write_file(service_path, service_content)
    chroot("systemctl enable capture-initramfs-log.service")

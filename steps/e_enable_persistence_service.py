from utils.shell import chroot, write_file, build_path


def e_enable_persistence_service() -> None:
    """
    Phase 2 of persistence setup: Enable systemd service.
    This runs AFTER d_setup_os_core because it requires systemd to be installed.
    """
    _install_persist_mount_service()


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

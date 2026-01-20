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
# Don't auto-add default shutdown dependencies (we don't need them)
DefaultDependencies=no
# Run after all filesystems in fstab are mounted (including /persist)
After=local-fs.target

[Service]
# Run script once and exit (not a daemon that stays running)
Type=oneshot
# The script to run
ExecStart=/usr/local/bin/mount-persisting-dirs.sh
# Keep service marked as active even after it finishes
RemainAfterExit=yes

[Install]
# Enable this service when something wants the filesystem target
WantedBy=local-fs.target
"""

    service_path = build_path("/etc/systemd/system/mount-persisting-dirs.service")
    write_file(service_path, service_content)
    chroot("systemctl enable mount-persisting-dirs.service")

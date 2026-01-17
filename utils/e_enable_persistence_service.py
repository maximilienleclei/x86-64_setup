from utils.shell import run_cmd


def e_enable_persistence_service():
    """
    Phase 2 of persistence setup: Enable systemd service.
    This runs AFTER d_setup_os_core because it requires systemd to be installed.
    """
    install_persist_mount_service()


def install_persist_mount_service():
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

    run_cmd("mkdir -p /mnt/build/etc/systemd/system")
    service_path = "/mnt/build/etc/systemd/system/mount-persisting-dirs.service"
    with open(service_path, "w") as f:
        f.write(service_content)

    run_cmd(f"arch-chroot /mnt/build systemctl enable mount-persisting-dirs.service")

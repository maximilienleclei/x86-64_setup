from utils.shell import run_cmd, chroot, build_path


def g_setup_user(username: str, password_hash: str) -> None:
    """Create user account with sudo privileges."""
    chroot(f"useradd -m -G wheel -p '{password_hash}' {username}")
    # Enable passwordless sudo for wheel group
    sudoers = build_path("/etc/sudoers")
    run_cmd(f"sed -i 's/^# %wheel ALL=(ALL:ALL) NOPASSWD: ALL/%wheel ALL=(ALL:ALL) NOPASSWD: ALL/' {sudoers}")

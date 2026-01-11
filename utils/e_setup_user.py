from utils.shell import run_cmd


def e_setup_user(username: str, password_hash: str, root: str = "/mnt"):
    # Set up user account and sudo access
    run_cmd(f"arch-chroot {root} useradd -m -G wheel -p '{password_hash}' {username}")
    run_cmd(f"sed -i 's/^# %wheel ALL=(ALL:ALL) NOPASSWD: ALL/%wheel ALL=(ALL:ALL) NOPASSWD: ALL/' {root}/etc/sudoers")

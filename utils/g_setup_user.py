from utils.shell import run_cmd


def g_setup_user(username: str, password_hash: str):
    run_cmd(f"arch-chroot /mnt/build useradd -m -G wheel -p '{password_hash}' {username}")
    run_cmd(f"sed -i 's/^# %wheel ALL=(ALL:ALL) NOPASSWD: ALL/%wheel ALL=(ALL:ALL) NOPASSWD: ALL/' /mnt/build/etc/sudoers")

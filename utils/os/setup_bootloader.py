from utils.shell import run_cmd


def setup_bootloader():
    run_cmd("arch-chroot /mnt bootctl install")

    configure_loader()
    create_boot_entry()
    install_impermanence_hooks()
    configure_mkinitcpio()
    run_cmd("arch-chroot /mnt mkinitcpio -P")


def configure_loader():
    loader_conf = """default cachyos.conf
timeout 10
console-mode max
editor no
"""
    run_cmd(f'echo "{loader_conf}" > /mnt/boot/loader/loader.conf')


def create_boot_entry():
    luks_uuid = run_cmd("blkid -s UUID -o value /dev/nvme0n1p2").stdout.strip()

    boot_entry = f"""title   CachyOS
linux   /vmlinuz-linux-cachyos
initrd  /initramfs-linux-cachyos.img
options cryptdevice=UUID={luks_uuid}:root:allow-discards root=/dev/mapper/root rootflags=subvol=@ rw
"""
    run_cmd(f'echo "{boot_entry}" > /mnt/boot/loader/entries/cachyos.conf')


def install_impermanence_hooks():
    # Copy hook files from old system
    pass


def configure_mkinitcpio():
    # Update HOOKS line in /etc/mkinitcpio.conf
    pass

from pathlib import Path
from utils.shell import run_cmd, chroot, write_file, build_path, BUILD_ROOT
from utils.misc import get_partition

PROJECT_ROOT = Path(__file__).parent.parent


def f_setup_bootloader(main_disk: str, kernel: str) -> None:
    """Setup systemd-boot bootloader with LUKS encryption support."""
    chroot("bootctl install")
    _configure_loader()
    _create_boot_entry(main_disk, kernel)
    _install_impermanence_hooks()
    _configure_mkinitcpio()
    chroot("mkinitcpio -P")


def _configure_loader() -> None:
    """Configure systemd-boot loader settings."""
    loader_conf = """default arch.conf
timeout 10
console-mode max
editor no
"""
    write_file(build_path("/boot/loader/loader.conf"), loader_conf)


def _create_boot_entry(main_disk: str, kernel: str) -> None:
    """Create boot entry with LUKS and btrfs subvolume configuration."""
    partition = get_partition(main_disk, 2)

    # Get LUKS UUID
    run_cmd(f"blkid -s UUID -o value {partition} > /tmp/luks_uuid")
    with open("/tmp/luks_uuid") as f:
        luks_uuid = f.read().strip()
    run_cmd("rm /tmp/luks_uuid")

    options = f"cryptdevice=UUID={luks_uuid}:root:allow-discards root=/dev/mapper/root rootflags=subvol=@ rw"

    boot_entry = f"""title   Arch
linux   /vmlinuz-{kernel}
initrd  /initramfs-{kernel}.img
options {options}
"""
    write_file(build_path("/boot/loader/entries/arch.conf"), boot_entry)


def _install_impermanence_hooks() -> None:
    """Install custom initcpio hooks for impermanence (restore @ from @clean on boot)."""
    hooks_dir = PROJECT_ROOT / "initcpio_impermanence"
    initcpio_hooks = build_path("/usr/lib/initcpio/hooks")
    initcpio_install = build_path("/usr/lib/initcpio/install")
    run_cmd(f"cp {hooks_dir}/hook {initcpio_hooks}/impermanence")
    run_cmd(f"cp {hooks_dir}/install {initcpio_install}/impermanence")


def _configure_mkinitcpio() -> None:
    """Configure mkinitcpio with required hooks for LUKS and impermanence."""
    hooks = (
        "base "              # Core initramfs, provides busybox/utilities
        "udev "              # Device manager, discovers hardware
        "keyboard "          # Keyboard input support (to type LUKS password)
        "block "             # Block device support (to access disks)
        "encrypt "           # LUKS/dm-crypt support (unlocks /dev/mapper/root)
        "impermanence "      # Our custom hook (restores @ from @clean)
        "filesystems"        # Mounts root filesystem (must be after impermanence)
    )
    mkinitcpio_conf = build_path("/etc/mkinitcpio.conf")
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' {mkinitcpio_conf}")

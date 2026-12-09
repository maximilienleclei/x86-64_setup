import shlex
from util.boot_transaction import SORT_KEY
from util.misc import get_partition
from util.shell import PROJECT_ROOT, run_cmd, chroot, write_file, build_path, BUILD_ROOT

INITCPIO_DIR = PROJECT_ROOT / "config/system/mkinitcpio"


def f_setup_bootloader(main_disk: str, kernel: str) -> None:
    """Set up systemd-boot, its Arch entry, and the build's initramfs."""
    # Install systemd-boot only when publishing the completed build.
    _configure_loader()
    _create_boot_entry(main_disk, kernel)
    _configure_boot_fstab(main_disk)
    _install_impermanence_hooks()
    _configure_mkinitcpio()
    chroot("mkinitcpio -P")


def _configure_loader() -> None:
    """Configure systemd-boot loader settings."""
    loader_conf = """default arch.conf
timeout 10
console-mode max
editor yes
"""
    write_file(build_path("/boot/loader/loader.conf"), loader_conf)


def _create_boot_entry(main_disk: str, kernel: str) -> None:
    """Create the standard boot entry with LUKS and btrfs configuration."""
    partition = get_partition(main_disk, 2)
    boot_partition = get_partition(main_disk, 1)
    run_cmd(f"blkid -s UUID -o value {partition} > /tmp/luks_uuid")
    with open("/tmp/luks_uuid") as file:
        luks_uuid = file.read().strip()
    run_cmd("rm /tmp/luks_uuid")

    # The EFI UUID lets the bootlog initcpio hook write diagnostics before
    # LUKS is unlocked. It is intentionally separate from the encrypted root.
    run_cmd(f"blkid -s UUID -o value {boot_partition} > /tmp/boot_uuid")
    with open("/tmp/boot_uuid") as file:
        boot_uuid = file.read().strip()
    run_cmd("rm /tmp/boot_uuid")

    options = (
        f"bootlog=UUID={boot_uuid} rd.log=all rd.debug "
        f"cryptdevice=UUID={luks_uuid}:root:allow-discards "
        "root=/dev/mapper/root rootflags=subvol=@ rw"
    )

    microcode_images = sorted((BUILD_ROOT / "boot").glob("*-ucode.img"))
    initrd_lines = "\n".join(f"initrd  /{image.name}" for image in microcode_images)
    initramfs_line = f"initrd  /initramfs-{kernel}.img"
    if initrd_lines:
        initrd_lines += "\n"

    # sort-key puts this entry above "Arch (previous build)", which
    # util/boot_transaction.py derives from it at the next update.
    boot_entry = f"""title   Arch
linux   /vmlinuz-{kernel}
{initrd_lines}{initramfs_line}
options {options}
sort-key {SORT_KEY}
"""
    write_file(build_path("/boot/loader/entries/arch.conf"), boot_entry)


def _install_impermanence_hooks() -> None:
    """Install custom initcpio hooks for impermanence (restore @ from @clean on boot)."""
    hooks_dir = INITCPIO_DIR / "impermanence"
    bootlog_dir = INITCPIO_DIR / "bootlog"
    initcpio_hooks = build_path("/usr/lib/initcpio/hooks")
    initcpio_install = build_path("/usr/lib/initcpio/install")
    run_cmd(f"cp {shlex.quote(str(hooks_dir / "hook"))} {initcpio_hooks}/impermanence")
    run_cmd(f"cp {shlex.quote(str(hooks_dir / "install"))} {initcpio_install}/impermanence")
    run_cmd(f"cp {shlex.quote(str(bootlog_dir / "hook"))} {initcpio_hooks}/bootlog")
    run_cmd(f"cp {shlex.quote(str(bootlog_dir / "install"))} {initcpio_install}/bootlog")


def _configure_mkinitcpio() -> None:
    """Configure mkinitcpio with required hooks for LUKS and impermanence."""
    hooks = (
        "base "              # Core initramfs, provides busybox/utilities
        "udev "              # Device manager, discovers hardware
        "microcode "         # Early CPU microcode updates
        "modconf "           # Kernel module configuration
        "kms "               # Early graphics modesetting (including i915)
        "keyboard "          # Keyboard input support (to type LUKS password)
        "block "             # Block device support (to access disks)
        "bootlog "           # Save initramfs diagnostics to the unencrypted EFI partition
        "encrypt "           # LUKS/dm-crypt support (unlocks /dev/mapper/root)
        "impermanence "      # Our custom hook (restores @ from @clean)
        "filesystems"        # Mounts root filesystem (must be after impermanence)
    )
    mkinitcpio_conf = build_path("/etc/mkinitcpio.conf")
    run_cmd(f"sed -i 's/^MODULES=.*/MODULES=(fat vfat)/' {mkinitcpio_conf}")
    run_cmd(f"sed -i 's/^HOOKS=.*/HOOKS=({hooks})/' {mkinitcpio_conf}")


def _configure_boot_fstab(main_disk: str) -> None:
    """The ESP is absent from genfstab because /boot is staged in @build."""
    import subprocess

    boot_uuid = subprocess.check_output(
        ["blkid", "-s", "UUID", "-o", "value", get_partition(main_disk, 1)],
        text=True,
    ).strip()
    if not boot_uuid:
        raise RuntimeError("Cannot identify EFI partition for /etc/fstab")
    fstab = build_path("/etc/fstab")
    lines = [line for line in fstab.read_text().splitlines()
             if len(line.split()) < 2 or line.split()[1] != "/boot"]
    lines.append(f"UUID={boot_uuid} /boot vfat defaults 0 2")
    write_file(fstab, "\n".join(lines) + "\n")

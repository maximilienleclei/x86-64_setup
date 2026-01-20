import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def d_setup_os_core(packages: list[str], hostname: str):
    copy_package_configs(hostname)
    # Clear boot partition to avoid file conflicts from previous installs
    run_cmd("rm -rf /mnt/build/boot/*")
    # Use yes to automatically accept default choices (1) for provider selection prompts
    run_cmd(f"yes 1 | pacstrap -C /mnt/build/etc/pacman.conf /mnt/build {' '.join(packages)}")
    run_cmd("genfstab -U /mnt/build | grep -v 'bind' >> /mnt/build/etc/fstab")
    # Fix subvolume reference: fstab generated with @build, but root should use @ after snapshot
    run_cmd("sed -i 's/subvol=@build/subvol=@/g' /mnt/build/etc/fstab")


def copy_package_configs(hostname: str):
    """Copy package manager configs to the build target."""
    run_cmd("mkdir -p /mnt/build/etc/pacman.d")
    run_cmd("mkdir -p /mnt/build/usr/share/pacman/keyrings")
    # Mirrorlists for CachyOS and Arch
    run_cmd("cp /etc/pacman.d/cachyos* /mnt/build/etc/pacman.d/")
    run_cmd("cp /etc/pacman.d/mirrorlist /mnt/build/etc/pacman.d/")
    # Keyrings for package signature verification
    run_cmd("cp /usr/share/pacman/keyrings/cachyos* /mnt/build/usr/share/pacman/keyrings/")
    run_cmd("cp -a /etc/pacman.d/gnupg /mnt/build/etc/pacman.d/")
    # DNS resolution
    run_cmd("cp /etc/resolv.conf /mnt/build/etc/resolv.conf")
    # Generate and write pacman.conf
    pacman_conf = generate_pacman_conf(hostname)
    with open("/mnt/build/etc/pacman.conf", "w") as f:
        f.write(pacman_conf)
    logger.info(f"Generated pacman.conf for {hostname}")


def generate_pacman_conf(hostname: str) -> str:
    """Generate pacman.conf with correct CachyOS repo order for the host."""
    # Desktop (Zen 4): znver4 > v4 > v3 > generic > Arch
    # Other hosts: v3 > generic > Arch
    desktop_only = ""
    if hostname == "desktop":
        desktop_only = """
# CachyOS Zen 4 optimized repos
[cachyos-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-core-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-extra-znver4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

# CachyOS v4 fallback repos
[cachyos-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-core-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist

[cachyos-extra-v4]
Include = /etc/pacman.d/cachyos-v4-mirrorlist
"""

    return f"""#
# /etc/pacman.conf
#

[options]
HoldPkg     = pacman glibc
Architecture = auto
Color
ILoveCandy
VerbosePkgLists
DisableDownloadTimeout
ParallelDownloads = 10
DownloadUser = alpm
SigLevel    = Required DatabaseOptional
LocalFileSigLevel = Optional
{desktop_only}
# CachyOS v3 repos (all hosts)
[cachyos-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos-core-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

[cachyos-extra-v3]
Include = /etc/pacman.d/cachyos-v3-mirrorlist

# CachyOS generic fallback
[cachyos]
Include = /etc/pacman.d/cachyos-mirrorlist

# Arch repos
[core]
Include = /etc/pacman.d/mirrorlist

[extra]
Include = /etc/pacman.d/mirrorlist

[multilib]
Include = /etc/pacman.d/mirrorlist
"""

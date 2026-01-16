import logging
import subprocess
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


# Check if CachyOS repos are already in pacman.conf (e.g., running from CachyOS live ISO)
def cachyos_repos_already_configured():
    result = subprocess.run(["grep", "-q", r"\[cachyos", "/etc/pacman.conf"])
    return result.returncode == 0


def enable_zram_swap():
    """Add extra zram swap for low-RAM systems running from live ISO."""
    # zramctl --find creates a new device, sets size, and outputs the path
    # We pipe it to mkswap and swapon in one command
    run_cmd("modprobe zram")
    run_cmd("device=$(zramctl --find --size 8G) && mkswap $device && swapon $device")


def d_setup_os_core(packages: list[str], hostname: str = "", mode: str = "install"):
    if mode == "install":
        if hostname == "laptop":
            enable_zram_swap()
        run_cmd("pacman -Syy")
        configure_cachyos_package_repos()

    copy_package_configs()
    run_cmd(f"pacstrap -C /mnt/build/etc/pacman.conf /mnt/build {' '.join(packages)}")
    run_cmd("genfstab -U /mnt/build | grep -v 'bind' >> /mnt/build/etc/fstab")
    # Fix subvolume reference: fstab generated with @build, but root should use @ after snapshot
    run_cmd("sed -i 's/subvol=@build/subvol=@/g' /mnt/build/etc/fstab")


def configure_cachyos_package_repos():
    """Download and install CachyOS repos (only needed on vanilla Arch live ISO)."""
    # Skip if already on CachyOS - repos are already configured
    if cachyos_repos_already_configured():
        logger.info("CachyOS repos already configured, skipping setup")
        return
    run_cmd("curl https://mirror.cachyos.org/cachyos-repo.tar.xz -o /tmp/cachyos-repo.tar.xz")
    run_cmd("tar xvf /tmp/cachyos-repo.tar.xz -C /tmp")
    run_cmd("yes | (cd /tmp/cachyos-repo && ./cachyos-repo.sh --install)")
    run_cmd("rm -rf /tmp/cachyos-repo /tmp/cachyos-repo.tar.xz")


def copy_package_configs():
    run_cmd("mkdir -p /mnt/build/etc/pacman.d")
    run_cmd("mkdir -p /mnt/build/usr/share/pacman/keyrings")
    # Without: pacstrap can't find CachyOS mirrors
    run_cmd("cp /etc/pacman.d/cachyos* /mnt/build/etc/pacman.d/")
    # Without: can't verify CachyOS package signatures
    run_cmd("cp /usr/share/pacman/keyrings/cachyos* /mnt/build/usr/share/pacman/keyrings/")
    # Without: installs vanilla Arch packages not CachyOS
    run_cmd("cp /etc/pacman.conf /mnt/build/etc/pacman.conf")
    # Without: can't verify any packages, pacstrap fails
    run_cmd("cp -a /etc/pacman.d/gnupg /mnt/build/etc/pacman.d/")
    # Without: can't resolve mirror URLs
    run_cmd("cp /etc/resolv.conf /mnt/build/etc/resolv.conf")
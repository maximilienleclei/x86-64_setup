import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def c_setup_os_core(packages: list[str], root: str = "/mnt", is_live_iso: bool = True):
    """Setup OS core via pacstrap. is_live_iso=True for install from ISO, False for rebuild."""
    if is_live_iso:
        run_cmd("pacman -Syy")
        configure_cachyos_package_repos()

    copy_package_configs(root)
    run_cmd(f"pacstrap -C {root}/etc/pacman.conf {root} {' '.join(packages)}")
    run_cmd(f"genfstab -U {root} >> {root}/etc/fstab")


def configure_cachyos_package_repos():
    """Download and install CachyOS repos (only needed on live ISO)."""
    run_cmd("curl https://mirror.cachyos.org/cachyos-repo.tar.xz -o /tmp/cachyos-repo.tar.xz")
    run_cmd("tar xvf /tmp/cachyos-repo.tar.xz -C /tmp")
    run_cmd("yes | (cd /tmp/cachyos-repo && ./cachyos-repo.sh --install)")
    run_cmd("rm -rf /tmp/cachyos-repo /tmp/cachyos-repo.tar.xz")


def copy_package_configs(root: str = "/mnt"):
    """Copy pacman configs to target. Works from live ISO or running system."""
    run_cmd(f"mkdir -p {root}/etc/pacman.d")
    run_cmd(f"mkdir -p {root}/usr/share/pacman/keyrings")
    # Without: pacstrap can't find CachyOS mirrors
    run_cmd(f"cp /etc/pacman.d/cachyos* {root}/etc/pacman.d/")
    # Without: can't verify CachyOS package signatures
    run_cmd(f"cp /usr/share/pacman/keyrings/cachyos* {root}/usr/share/pacman/keyrings/")
    # Without: installs vanilla Arch packages not CachyOS
    run_cmd(f"cp /etc/pacman.conf {root}/etc/pacman.conf")
    # Without: can't verify any packages, pacstrap fails
    run_cmd(f"cp -a /etc/pacman.d/gnupg {root}/etc/pacman.d/")
    # Without: can't resolve mirror URLs
    run_cmd(f"cp /etc/resolv.conf {root}/etc/resolv.conf")

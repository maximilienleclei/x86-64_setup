import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def setup_for_pacstrap():
    logger.info("Setting up for pacstrap...")

    run_cmd("mkdir -p /mnt/etc")
    run_cmd('echo "KEYMAP=us" > /mnt/etc/vconsole.conf')

    logger.info("Refreshing package databases...")
    run_cmd("pacman -Syy")

    logger.info("Copying CachyOS configuration...")
    run_cmd("mkdir -p /mnt/etc/pacman.d")
    run_cmd("mkdir -p /mnt/usr/share/pacman/keyrings")
    run_cmd("cp /etc/pacman.d/cachyos* /mnt/etc/pacman.d/")
    run_cmd("cp /usr/share/pacman/keyrings/cachyos* /mnt/usr/share/pacman/keyrings/")
    run_cmd("cp /etc/pacman.conf /mnt/etc/pacman.conf")
    run_cmd("cp -a /etc/pacman.d/gnupg /mnt/etc/pacman.d/")

    logger.info("Copying DNS configuration...")
    run_cmd("cp /etc/resolv.conf /mnt/etc/resolv.conf")

    logger.info("Pre-pacstrap setup complete")

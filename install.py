import logging
from utils import detect_hostname
from utils.install import create_subvolumes
from config.loader import load_config

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)
    # Create the @ and @persist subvolumes on the target Btrfs filesystem
    mount_point = "/mnt"
    if not create_subvolumes(mount_point):
        logger.error("Installation failed: could not create subvolumes")
        exit(1)
    # Installation completed successfully
    logger.info("CachyOS installation complete!")

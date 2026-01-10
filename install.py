import logging
from utils.install import setup_subvolumes, setup_main_disk, mount_subvolumes, mount_boot
from config.loader import load_config
from config.utils import detect_hostname

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    setup_main_disk(config.main_disk)
    setup_subvolumes()
    mount_subvolumes(config.main_disk)
    mount_boot(config.main_disk)

    logger.info("CachyOS installation complete!")

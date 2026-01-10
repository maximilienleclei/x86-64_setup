import logging
from utils import wipe_partition_format, create_mount_subvolumes, setup_os_core, setup_bootloader
from config.loader import load_config
from config.utils import detect_hostname

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    wipe_partition_format(config.main_disk)
    create_mount_subvolumes(config.main_disk)
    setup_os_core(config.packages.core)
    setup_bootloader(config.main_disk, config.kernel)

    logger.info("CachyOS installation complete!")

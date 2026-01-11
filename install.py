import logging
from utils import wipe_partition_format, create_mount_subvolumes, setup_os_core, setup_bootloader, configure_system, cleanup_install
from config.loader import load_config
from config.utils import detect_hostname

logger = logging.getLogger(__name__)


# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')


if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    try:
        wipe_partition_format(config.main_disk)
        create_mount_subvolumes(config.main_disk)
        setup_os_core(config.packages.core)
        setup_bootloader(config.main_disk, config.kernel)
        configure_system(config.username, config.password_hash, config.packages.extra, config.hostname, config.persisting_dirs, config.packages.sandboxed)
    except BaseException:
        cleanup_install(config.main_disk)
        raise

    cleanup_install(config.main_disk)
    logger.info("CachyOS installation complete!")

import logging
from utils import (
    a_wipe_partition_format,
    b_create_mount_subvolumes_install,
    c_setup_os_core,
    d_setup_bootloader,
    e_setup_user,
    f_install_non_core_packages,
    g_configure_system_settings,
    h_setup_persistence,
    z_cleanup_install,
)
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
        a_wipe_partition_format(config.main_disk)
        b_create_mount_subvolumes_install(config.main_disk)
        c_setup_os_core(config.packages.core)
        d_setup_bootloader(config.main_disk, config.kernel)
        e_setup_user(config.username, config.password_hash)
        f_install_non_core_packages(config.packages.extra, config.packages.sandboxed, config.username)
        g_configure_system_settings(config.hostname, config.username)
        h_setup_persistence(config.persisting_dirs, config.username)
        logger.info("CachyOS installation complete!")
    finally:
        z_cleanup_install(config.main_disk)

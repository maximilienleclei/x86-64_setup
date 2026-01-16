import logging
from utils import (
    a_wipe_partition_format,
    b_create_mount_subvolumes,
    c_setup_persistence,
    d_setup_os_core,
    e_setup_bootloader,
    f_setup_user,
    g_install_non_core_packages,
    h_configure_system_settings,
    i_setup_storage,
    z_cleanup,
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
        b_create_mount_subvolumes(config.main_disk, mode="install")
        d_setup_os_core(config.packages.core, config.hostname)
        e_setup_bootloader(config.main_disk, config.kernel, config.hostname)
        f_setup_user(config.username, config.password_hash)
        c_setup_persistence(config.persisting_dirs, config.username)
        g_install_non_core_packages(config.packages.extra, config.username)
        h_configure_system_settings(config.hostname, config.username)
        i_setup_storage(config.storage, config.username)
        logger.info("Arch build complete!")
    finally:
        z_cleanup(config.main_disk)

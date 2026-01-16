import logging
import os
from pathlib import Path
from config.loader import load_config
from config.utils import detect_hostname
from utils import (
    b_create_mount_subvolumes,
    c_setup_persistence,
    d_setup_os_core,
    e_setup_bootloader,
    f_setup_user,
    g_install_non_core_packages,
    h_configure_system_settings,
    i_setup_storage,
    j_setup_audio_driver,
    z_cleanup,
)

logger = logging.getLogger(__name__)

# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')

PROJECT_ROOT = Path(__file__).parent

if __name__ == "__main__":

    if os.geteuid() != 0:                                                                                                                                 
        logger.error("This script must be run with sudo")                                                                                                 
        sys.exit(1)

    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    try:
        b_create_mount_subvolumes(config.main_disk, mode="rebuild")
        d_setup_os_core(config.packages.core, config.hostname, mode="rebuild")
        e_setup_bootloader(config.main_disk, config.kernel, config.hostname)
        f_setup_user(config.username, config.password_hash)
        c_setup_persistence(config.persisting_dirs, config.username)
        g_install_non_core_packages(config.packages.extra, config.username)
        h_configure_system_settings(config.hostname, config.username)
        j_setup_audio_driver(config.hostname)
        i_setup_storage(config.storage, config.username)
        logger.info("Arch rebuild complete!")
    finally:
        z_cleanup()

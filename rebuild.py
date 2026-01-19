import logging
import os
import sys
from pathlib import Path
from config.loader import load_config
from config.utils import detect_hostname
from utils import (
    b_create_mount_subvolumes,
    c_mount_persistence_dirs,
    d_setup_os_core,
    e_enable_persistence_service,
    f_setup_bootloader,
    g_setup_user,
    h_install_non_core_packages,
    i_configure_system_settings,
    j_setup_storage,
    k_setup_audio_driver,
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

    success = False
    try:
        b_create_mount_subvolumes(config.main_disk, mode="rebuild")
        c_mount_persistence_dirs(config.persisting_dirs, config.username)
        d_setup_os_core(config.packages.core, config.hostname, mode="rebuild")
        e_enable_persistence_service()
        f_setup_bootloader(config.main_disk, config.kernel, config.hostname)
        g_setup_user(config.username, config.password_hash)
        h_install_non_core_packages(config.packages.extra, config.username)
        i_configure_system_settings(config.hostname, config.username)
        j_setup_storage(config.volume_storage, config.storage_letter, config.username)
        k_setup_audio_driver(config.hostname)
        success = True
        logger.info("Arch rebuild complete!")
    finally:
        z_cleanup(success=success)

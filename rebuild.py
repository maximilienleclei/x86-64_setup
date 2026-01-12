import logging
from pathlib import Path
from config.loader import load_config
from config.utils import detect_hostname
from utils import (
    b_create_mount_subvolumes_rebuild,
    c_setup_os_core,
    d_setup_bootloader,
    e_setup_user,
    f_setup_persistence,
    g_install_non_core_packages,
    h_configure_system_settings,
    z_cleanup_rebuild,
)

logger = logging.getLogger(__name__)

# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')

PROJECT_ROOT = Path(__file__).parent

if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    try:
        b_create_mount_subvolumes_rebuild(config.main_disk)
        c_setup_os_core(config.packages.core, is_live_iso=False)
        d_setup_bootloader(config.main_disk, config.kernel, install_bootctl=False)
        e_setup_user(config.username, config.password_hash)
        f_setup_persistence(config.persisting_dirs, config.username)
        g_install_non_core_packages(config.packages.extra, config.packages.sandboxed, config.username)
        h_configure_system_settings(config.hostname, config.username)
    finally:
        z_cleanup_rebuild()

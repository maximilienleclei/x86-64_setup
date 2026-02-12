import logging
import os
import sys
from step import (
    a_wipe_partition_format,
    b_create_mount_subvolumes,
    c_mount_persisting_dirs,
    d_setup_os_core,
    e_enable_persistence_service,
    f_setup_bootloader,
    g_setup_user,
    h_install_packages,
    i_enable_services,
    j_configure_system,
    k_configure_gpu,
    l_configure_hardware,
    m_copy_home_files,
    n_setup_apps,
    o_configure_session,
    p_setup_storage,
    q_setup_audio_driver,
    z_cleanup,
)
from config.loader import load_config
from config.util import detect_hostname

logger = logging.getLogger(__name__)


# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')


if __name__ == "__main__":

    if os.geteuid() != 0:
        logger.error("This script must be run with sudo")
        sys.exit(1)

    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    success = False
    try:
        a_wipe_partition_format(config.main_disk)
        b_create_mount_subvolumes(config.main_disk, mode="install")
        c_mount_persisting_dirs(config.persisting_dirs, config.username)
        d_setup_os_core(config.packages.core, config.hostname)
        e_enable_persistence_service()
        f_setup_bootloader(config.main_disk, config.kernel)
        g_setup_user(config.username, config.password_hash)
        h_install_packages(config.packages.extra, config.username)
        i_enable_services(config.username, config.hostname)
        j_configure_system(config.hostname)
        k_configure_gpu(config.gpu_env_vars)
        l_configure_hardware(config.hostname)
        m_copy_home_files(config.username, config.hostname)
        n_setup_apps(config.username, config.hostname, config.volume_storage, config.storage_letter)
        o_configure_session(config.username, config.hostname, config.storage_letter, config.default_session)
        p_setup_storage(config.volume_storage, config.storage_letter, config.username)
        q_setup_audio_driver(config.hostname)

        # Fix ownership of home directory before promoting @build to @clean.
        # Build steps run as root, leaving files root-owned. The chroot has
        # bind mounts from @persist active, so this fixes both @build and @persist.
        from util.shell import chroot
        chroot(f"chown -R --from=root:root {config.username}:{config.username} /home/{config.username}")

        success = True
        logger.info("Arch build complete!")
    finally:
        z_cleanup(config.main_disk, success=success)

import argparse
import getpass
import logging
import os
import sys
import tempfile
from pathlib import Path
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
    q_setup_drivers,
    z_cleanup,
)
from config.loader import load_config
from config.util import detect_hostname
from step.kernel_policy import (
    KernelMode,
    finalize_kernel_policy,
    preserve_active_kernel,
    prepare_for_build,
)
from util.build_logging import (
    finish_build_logging,
    initialize_build_logging,
    prepare_build_log_for_cleanup,
    promote_build_log,
)
from util.misc import get_partition
from util.shell import BUILD_ROOT, run_cmd
from util.live_network import connect_live_wifi

logger = logging.getLogger(__name__)


# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')


def unlock_luks(main_disk: str) -> None:
    """Unlock the LUKS partition if not already open."""
    if Path("/dev/mapper/root").exists():
        logger.info("LUKS volume already open, skipping unlock")
        return

    system_partition = get_partition(main_disk, 2)
    passphrase = getpass.getpass("Enter LUKS passphrase: ")

    tmpkey = None
    try:
        tmpkey = tempfile.NamedTemporaryFile(mode='w', delete=False)
        os.chmod(tmpkey.name, 0o600)
        tmpkey.write(passphrase)
        tmpkey.close()
        run_cmd(f"cryptsetup open --allow-discards --key-file {tmpkey.name} {system_partition} root")
    finally:
        if tmpkey and os.path.exists(tmpkey.name):
            os.unlink(tmpkey.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Build or update the immutable Arch system."
    )
    parser.add_argument("mode", choices=("install", "update"))
    kernel_group = parser.add_mutually_exclusive_group()
    kernel_group.add_argument(
        "--usb_kernel",
        action="store_true",
        help="Use the live USB kernel and persist it as the kernel pin.",
    )
    kernel_group.add_argument(
        "--latest_kernel",
        action="store_true",
        help="Clear an active kernel pin and trial the repository's latest kernel.",
    )
    args = parser.parse_args()
    mode = args.mode
    if mode == "install" and (args.usb_kernel or args.latest_kernel):
        parser.error("kernel policy flags are only valid with update")

    kernel_mode: KernelMode = (
        "usb" if args.usb_kernel else "latest" if args.latest_kernel else "normal"
    )

    if os.geteuid() != 0:
        logger.error("This script must be run with sudo")
        sys.exit(1)

    hostname = detect_hostname()
    initialize_build_logging(mode)
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    success = False
    try:
        if mode == "install":
            # Ensure the live environment is online before any destructive
            # operation. Credentials are prompted at runtime and kept out of
            # the repository, ISO, target filesystem, and build log.
            connect_live_wifi()
            a_wipe_partition_format(config.main_disk)
        else:
            unlock_luks(config.main_disk)

        b_create_mount_subvolumes(config.main_disk, mode=mode)
        c_mount_persisting_dirs(
            config.persisting_dirs, config.username, config.legacy_username
        )
        prepare_for_build(
            config.kernel,
            kernel_mode,
            install=mode == "install",
        )
        if mode == "update":
            preserve_active_kernel(config.kernel, config.main_disk)
        build_log_path = promote_build_log(BUILD_ROOT / "var/log/boot/arch-setup")
        if build_log_path:
            logger.info(f"Automatic build transcript: {build_log_path}")
        d_setup_os_core(config.packages.core, config.hostname, kernel_mode)
        e_enable_persistence_service()
        f_setup_bootloader(config.main_disk, config.kernel)
        g_setup_user(
            config.username,
            config.password_hash,
            generate_ssh_key=mode == "install",
            ssh_key_comment=f"{config.username}@{config.hostname}",
        )
        h_install_packages(config.packages.extra, config.username)
        i_enable_services(config.username, config.hostname)
        j_configure_system(config.hostname)
        k_configure_gpu(config.gpu_env_vars)
        l_configure_hardware(config.hostname, config.kernel)
        m_copy_home_files(config.username, config.hostname)
        n_setup_apps(
            config.username,
            config.hostname,
            config.volume_storage,
            config.main_disk_name,
        )
        o_configure_session(
            config.username,
            config.hostname,
            config.main_disk_name,
            config.default_session,
        )
        p_setup_storage(
            config.volume_storage,
            config.main_disk_name,
            config.username,
        )
        q_setup_drivers(config.hostname)

        # Fix ownership of home directory before promoting @build to @clean.
        # Build steps run as root, leaving files root-owned. The chroot has
        # bind mounts from @persist active, so this fixes both @build and @persist.
        from util.shell import chroot
        chroot(f"chown -R --from=root:root {config.username}:{config.username} /home/{config.username}")

        # This is intentionally the last mutating build step. The state file
        # and boot-counted entries are only staged after every root step has
        # succeeded, so a failed build keeps the old boot selection intact.
        finalize_kernel_policy(
            config.main_disk,
            config.kernel,
            config.hostname,
            kernel_mode,
            install=mode == "install",
        )

        success = True
        logger.info(f"Arch {mode} complete!")
    finally:
        # The cleanup step unmounts /mnt/build and uses fuser against it, so
        # close the target-mounted transcript before cleanup starts.
        prepare_build_log_for_cleanup()
        try:
            if mode == "install":
                z_cleanup(config.main_disk, success=success)
            else:
                z_cleanup(success=success)
        finally:
            finish_build_logging()

import getpass
import logging
import os
import sys
import tempfile
from pathlib import Path


# Proton Drive's folders (config/base.toml proton_drive_sync_only): the home is its folder
_SYNCED_ROOTS = tuple(Path(f"/home/max/{name}").resolve() for name in ("consume", "exist", "produce"))
_USER_RUNTIME_ROOT = Path("/home/max/.cache")
_ROOT_RUNTIME_ROOT = Path("/var/tmp/x86-64-setup")


def _is_inside_synced_folder(path: Path) -> bool:
    try:
        resolved = path.expanduser().resolve()
        return any(resolved.is_relative_to(root) for root in _SYNCED_ROOTS)
    except (OSError, RuntimeError, ValueError):
        return False


def _configure_python_runtime() -> None:
    """Set safe runtime locations before importing the project modules.

    build.py and sync_home_files.py each carry a copy of this block on
    purpose: it must run before the first project import, otherwise that
    import would already write bytecode into the Proton Drive-synced checkout.
    Keep the two copies identical.
    """
    runtime_root = (
        _ROOT_RUNTIME_ROOT if os.geteuid() == 0 else _USER_RUNTIME_ROOT
    )

    pycache_prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if not pycache_prefix or _is_inside_synced_folder(Path(pycache_prefix)):
        pycache_prefix = str(runtime_root / "python")
    os.environ["PYTHONPYCACHEPREFIX"] = pycache_prefix
    sys.pycache_prefix = pycache_prefix

    cache_home = os.environ.get("XDG_CACHE_HOME")
    if not cache_home or _is_inside_synced_folder(Path(cache_home)):
        os.environ["XDG_CACHE_HOME"] = str(runtime_root)

    temp_dir = os.environ.get("TMPDIR")
    if not temp_dir or _is_inside_synced_folder(Path(temp_dir)):
        os.environ["TMPDIR"] = "/tmp"


_configure_python_runtime()


from build import (
    a_wipe_partition_format,
    b_create_mount_subvolumes,
    c_mount_persisting_dirs,
    configure_main_partition_name,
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
    r_prune_caches,
    s_sign_boot_files,
    t_link_resolv_conf,
    resolve_main_partition_name,
    z_cleanup,
)
from build.m_copy_home_files import fix_home_ownership
from config.loader import load_config
from config.util import detect_hostname
from util.disk_password import apply_disk_password, update_password
from util.login_password import checkout_on_this_machine, install_password
from util.build_logging import (
    finish_build_logging,
    initialize_build_logging,
    prepare_build_log_for_cleanup,
    promote_build_log,
)
from util.misc import get_partition
from util.shell import BUILD_ROOT, CommandError, acquire_build_lock, run_cmd
from util.live_network import connect_live_wifi

logger = logging.getLogger(__name__)


# Configure root logger to show all log levels (DEBUG and above)
logging.basicConfig(level=logging.DEBUG, format='%(levelname)s - %(name)s - %(message)s')


def link_secrets(project_root: Path, main_checkout: Path | None = None) -> bool:
    """Give a checkout without ``private/secrets/`` (a git worktree: it is git-ignored,
    and Proton Drive syncs it into the main checkout only) a link to the main
    checkout's, so the image keeps its certificates, passwords and keys.
    Returns whether ``private/secrets/`` is there now."""
    main_checkout = main_checkout or checkout_on_this_machine()
    secrets = project_root / "private/secrets"
    if secrets.exists():
        return True
    if not (main_checkout / "private/secrets").is_dir():
        return False
    secrets.parent.mkdir(exist_ok=True)
    secrets.symlink_to(main_checkout / "private/secrets")
    return True


def confirm_install(main_disk: str) -> bool:
    """Require explicit confirmation before entering the destructive workflow."""
    print(
        f"\nWARNING: install will ERASE ALL DATA on {main_disk}.\n"
        "This includes the existing operating system and personal files.\n"
        "To update the existing system, run: sudo python build.py update\n"
    )
    try:
        return input("Type ERASE to proceed, or press Enter to cancel: ") == "ERASE"
    except (EOFError, KeyboardInterrupt):
        return False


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
    if len(sys.argv) != 2 or sys.argv[1] not in ("install", "update"):
        print("Usage: sudo python build.py <install|update>")
        sys.exit(1)

    mode = sys.argv[1]

    if mode == "update" and not link_secrets(Path(__file__).resolve().parent):
        print("No private/secrets/ here or in the main checkout: the new image would lack every "
              "certificate, password and key. Is Proton Drive synced?")
        sys.exit(1)

    if os.geteuid() != 0:
        logger.error("This script must be run with sudo")
        sys.exit(1)

    build_lock = acquire_build_lock()
    if build_lock is None:
        print("Another build is running (build.py holds /run/x86-64-setup-build.lock): "
              "wait for it to finish.")
        sys.exit(1)

    hostname = detect_hostname()
    initialize_build_logging(mode)
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)

    # Cancellation must stay outside the try/finally: cleanup itself mounts
    # filesystems, deletes build subvolumes, and attempts to close LUKS.
    if mode == "install" and not confirm_install(config.main_disk):
        logger.info("Installation cancelled; target disk was not changed")
        finish_build_logging()
        sys.exit(1)

    # The password is never in the repository (util/login_password.py).
    if mode == "install":
        # One password for the disk and the login, asked before anything is
        # erased.
        password, password_hash = install_password(config.username)
    else:
        # A changed synced password is taken only if you confirm it. The
        # disk gets it only after a successful build, together with the
        # login password of the new image.
        password_hash, disk_password = update_password(
            get_partition(config.main_disk, 2), hostname, config.username
        )

    success = False
    try:
        main_partition_name = resolve_main_partition_name(
            config.main_disk, config.main_partition_name
        )
        if mode == "install":
            # Ensure the live environment is online before any destructive
            # operation. Credentials are prompted at runtime and kept out of
            # the repository, ISO, target filesystem, and build log.
            connect_live_wifi()
            a_wipe_partition_format(
                config.main_disk, main_partition_name, password
            )
        else:
            unlock_luks(config.main_disk)
            if main_partition_name:
                configure_main_partition_name(
                    config.main_disk, main_partition_name
                )

        b_create_mount_subvolumes(config.main_disk, mode=mode)
        c_mount_persisting_dirs(
            config.persisting_dirs, config.username, config.legacy_username, config.persisting_moved
        )
        build_log_path = promote_build_log(BUILD_ROOT / "var/log/boot/arch-setup")
        if build_log_path:
            logger.info(f"Automatic build transcript: {build_log_path}")
        d_setup_os_core(config.packages.core, config.hostname)
        e_enable_persistence_service()
        f_setup_bootloader(config.main_disk, config.kernel)
        g_setup_user(
            config.username,
            password_hash,
            generate_ssh_key=mode == "install",
            ssh_key_comment=f"{config.username}@{config.hostname}",
        )
        h_install_packages(config.packages.extra, config.username, config.retroarch_cores, config.hostname)
        i_enable_services(config.username, config.hostname)
        j_configure_system(config.hostname, config.username, config.machine_state, config.llm_direct_link)
        k_configure_gpu(config.gpu_env_vars)
        l_configure_hardware(config.hostname, config.kernel)
        m_copy_home_files(config.username, config.hostname)
        n_setup_apps(
            config.username,
            config.hostname,
            config.volume_storage,
            config.proton_drive,
            config.llm_direct_link,
        )
        o_configure_session(
            config.username,
            config.hostname,
            config.main_disk,
            main_partition_name,
            config.dolphin_show_nextcloud,
            config.default_session,
        )
        p_setup_storage(
            config.volume_storage,
            config.username,
            config.proton_drive_on_drive,
        )
        q_setup_drivers(config.hostname)
        r_prune_caches(config.username)
        s_sign_boot_files(config.kernel, config.packages.extra)

        fix_home_ownership(config.username, mode)
        # Last: nothing may run in the new system after it (its docstring).
        t_link_resolv_conf()

        success = True
        logger.info(f"Arch {mode} build complete; finalizing boot files")
    except CommandError as error:
        # The failed command and its call stack are already in the log. The
        # cleanup below still runs; the exit status reports the failure.
        logger.error("Build stopped: %s", error)
    finally:
        # The cleanup step unmounts /mnt/build and uses fuser against it, so
        # close the target-mounted transcript before cleanup starts.
        prepare_build_log_for_cleanup()
        try:
            if mode == "install":
                z_cleanup(config.main_disk, success=success)
            else:
                z_cleanup(success=success, boot_disk=config.main_disk)
                if success:
                    apply_disk_password(
                        get_partition(config.main_disk, 2), disk_password
                    )
        finally:
            finish_build_logging()

    if not success:
        sys.exit(1)

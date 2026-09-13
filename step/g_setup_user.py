import logging

from util.shell import run_cmd, chroot, chroot_user, build_path


logger = logging.getLogger(__name__)


def g_setup_user(
    username: str,
    password_hash: str,
    *,
    generate_ssh_key: bool = False,
    ssh_key_comment: str | None = None,
) -> None:
    """Create user account with sudo privileges."""
    chroot(f"useradd -m -G wheel -p '{password_hash}' {username}")
    _prepare_user_home(username)
    # Enable passwordless sudo for wheel group
    sudoers = build_path("/etc/sudoers")
    run_cmd(f"sed -i 's/^# %wheel ALL=(ALL:ALL) NOPASSWD: ALL/%wheel ALL=(ALL:ALL) NOPASSWD: ALL/' {sudoers}")

    if generate_ssh_key:
        _generate_ssh_key(username, ssh_key_comment or username)


def _prepare_user_home(username: str) -> None:
    """Make XDG parents writable after persistence setup created them as root.

    Persistence directories are created and mounted before the user exists, so
    ``useradd -m`` can leave an existing home tree owned by root.  Package
    checks run as the target user immediately after this step and need to be
    able to create ordinary cache, config, and state files there.
    """
    home = f"/home/{username}"
    chroot(
        f"mkdir -p {home}/.cache {home}/.config "
        f"{home}/.local/share {home}/.local/state"
    )
    chroot(
        f"chown {username}:{username} {home} {home}/.cache {home}/.config "
        f"{home}/.local {home}/.local/share {home}/.local/state"
    )


def _generate_ssh_key(username: str, comment: str) -> None:
    """Create the user's default key during a fresh, non-interactive install.

    The SSH directory is persistent, so an existing key must never be replaced
    when the build target is recreated. The key is intentionally generated
    without a passphrase because this function is used by the unattended
    install path; users can add one later with ssh-keygen or ssh-keygen -p.
    """
    ssh_dir = f"/home/{username}/.ssh"
    private_key = build_path(f"{ssh_dir}/id_ed25519")

    if private_key.is_file():
        logger.info("Existing SSH key found at %s; keeping it", private_key)
        return

    # The persistence mount may have been created before the user account.
    # Make it writable by the account before running ssh-keygen as that user.
    chroot(f"mkdir -p {ssh_dir}")
    chroot(f"chown {username}:{username} {ssh_dir}")
    chroot(f"chmod 700 {ssh_dir}")
    chroot_user(
        f'ssh-keygen -q -t ed25519 -N "" -C "{comment}" '
        f"-f {ssh_dir}/id_ed25519",
        username,
    )
    chroot(f"chmod 600 {ssh_dir}/id_ed25519")
    chroot(f"chmod 644 {ssh_dir}/id_ed25519.pub")
    logger.info("Generated SSH key at %s/id_ed25519", ssh_dir)

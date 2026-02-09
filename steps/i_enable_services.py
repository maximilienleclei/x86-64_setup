from utils.shell import chroot, write_file, user_home, HostName
from utils.hosts import get_host_config


def i_enable_services(username: str, hostname: HostName) -> None:
    """Enable core systemd services."""
    host = get_host_config(hostname)

    # NTP time synchronization
    chroot("systemctl enable systemd-timesyncd")
    # Display manager - provides login screen
    chroot("systemctl enable sddm")
    # Network manager - provides network connectivity
    chroot("systemctl enable NetworkManager")
    # Bluetooth daemon
    chroot("systemctl enable bluetooth")

    # Mask gnome-keyring socket so PAM handles startup and auto-unlocks with login password
    home = user_home(username)
    mask_dir = home / ".config/systemd/user"
    mask_dir.mkdir(parents=True, exist_ok=True)
    (mask_dir / "gnome-keyring-daemon.socket").symlink_to("/dev/null")
    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd")

    # TLP power management (laptop13 only)
    if host.needs_tlp:
        chroot("systemctl enable tlp.service")
        # Mask systemd-rfkill services (conflicts with TLP's radio device management)
        chroot("systemctl mask systemd-rfkill.service systemd-rfkill.socket")

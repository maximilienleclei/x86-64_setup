from util.shell import chroot, user_home, HostName


def i_enable_services(username: str, hostname: HostName) -> None:
    """Enable core systemd services."""
    # NTP time synchronization
    chroot("systemctl enable systemd-timesyncd")
    # Display manager - provides login screen
    chroot("systemctl enable sddm")
    # Network manager - provides network connectivity
    chroot("systemctl enable NetworkManager")
    # Bluetooth daemon
    chroot("systemctl enable bluetooth")

    # Mask user services that aren't needed
    home = user_home(username)
    mask_dir = home / ".config/systemd/user"
    mask_dir.mkdir(parents=True, exist_ok=True)
    # PAM handles gnome-keyring startup and auto-unlocks with login password
    (mask_dir / "gnome-keyring-daemon.socket").symlink_to("/dev/null")
    # Document portal creates unwanted ~/.var/app/ directories for flatpak
    (mask_dir / "xdg-document-portal.service").symlink_to("/dev/null")
    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd")

    # TLP power management (MacBook only)
    if hostname == "macbook":
        chroot("systemctl enable upower.service")
        chroot("systemctl enable tlp.service")
        # Mask systemd-rfkill services (conflicts with TLP's radio device management)
        chroot("systemctl mask systemd-rfkill.service systemd-rfkill.socket")

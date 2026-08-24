from util.shell import chroot, chroot_user, user_home, HostName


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
    # GNOME Keyring provides Secret Service for applications such as Proton VPN.
    # Keep KWallet's native D-Bus API available for KDE applications.
    keyring_socket = mask_dir / "gnome-keyring-daemon.socket"
    if keyring_socket.is_symlink() or keyring_socket.is_file():
        keyring_socket.unlink()

    # KDE's Secret Service bridge currently crashes while Proton VPN stores its
    # login token. Use GNOME Keyring for Secret Service and retain KWallet for
    # KDE-native wallet clients. KDE documents these settings as the supported
    # migration path to a third-party Secret Service provider.
    chroot_user(
        "kwriteconfig6 --file kwalletrc --group KSecretD --key Enabled false",
        username,
    )
    chroot_user(
        "kwriteconfig6 --file kwalletrc --group Migration "
        "--key MigrateTo3rdParty true",
        username,
    )
    # Document portal creates unwanted ~/.var/app/ directories for flatpak
    (mask_dir / "xdg-document-portal.service").symlink_to("/dev/null")
    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd")

    # TLP power management (MacBook only)
    if hostname == "macbook":
        chroot("systemctl enable upower.service")
        chroot("systemctl enable tlp.service")
        # Mask systemd-rfkill services (conflicts with TLP's radio device management)
        chroot("systemctl mask systemd-rfkill.service systemd-rfkill.socket")

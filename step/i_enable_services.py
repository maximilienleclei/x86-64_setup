from util.shell import chroot, user_home, HostName


_FORTICLIENT_HOSTS = {"desktop", "macbook", "legion"}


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

    # Headscale is a self-hosted coordination server.  Keep it on the
    # always-on desktop only; its package-provided unit already applies the
    # upstream service sandbox and runs as the dedicated headscale user.
    if hostname == "desktop":
        chroot("systemctl enable headscale.service")

    # FortiClient's scheduler is the headless VPN backend.  Keep the GUI and
    # tray manual, but start this service so the sandboxed clients can use it.
    if hostname in _FORTICLIENT_HOSTS:
        chroot("systemctl enable forticlient.service")

    # Mask user services that aren't needed
    home = user_home(username)
    mask_dir = home / ".config/systemd/user"
    mask_dir.mkdir(parents=True, exist_ok=True)
    # Use KWallet as the single active Secret Service provider. KDE applications
    # use KWallet natively, while Proton VPN and other cross-desktop clients use
    # KWallet's Secret Service compatibility service. GNOME Keyring remains
    # package-installed only when Proton/QtKeychain dependencies require it.
    for unit_name in ("gnome-keyring-daemon.socket", "gnome-keyring-daemon.service"):
        unit_path = mask_dir / unit_name
        if unit_path.exists() or unit_path.is_symlink():
            unit_path.unlink()
        unit_path.symlink_to("/dev/null")

    # Run directly as the user instead of through a login-shell `su`. The
    # latter sources the target's terminal profile and can fail in the
    # non-interactive chroot used by update builds.
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwalletrc "
        "--group KSecretD --key Enabled true"
    )
    chroot(
        f"sudo -u {username} kwriteconfig6 --file kwalletrc "
        "--group Migration --key MigrateTo3rdParty false"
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

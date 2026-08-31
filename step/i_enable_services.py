from pathlib import Path

from util.shell import chroot, user_home, write_file, build_path, HostName


_FORTICLIENT_HOSTS = {"desktop", "macbook", "legion"}
_TAILSCALE_HOSTS = {"desktop", "macbook", "deck", "legion"}
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_KWALLET_INITIALIZER_SOURCE = _PROJECT_ROOT / "config/kwallet/initialize.py"
_KWALLET_INITIALIZER_TARGET = "/usr/local/libexec/arch-setup-kwallet"
_KWALLET_CONFIG = """[Wallet]
First Use=false
Launch Manager=false
Close When Idle=false
Prompt on Open=false
Leave Open=true
Enabled=true
Idle Timeout=10
Default Wallet=kdewallet
Use One Wallet=true
Local Wallet=kdewallet

[KSecretD]
Enabled=true

[Migration]
MigrateTo3rdParty=false

[org.freedesktop.secrets]
apiEnabled=true
"""


def i_enable_services(username: str, hostname: HostName) -> None:
    """Enable core systemd services."""
    # OpenSSH server - accept remote connections on every installed host.
    # sshd.service pulls in sshdgenkeys.service on first boot when host keys
    # have not been generated yet.
    chroot("systemctl enable sshd.service")
    # NTP time synchronization
    chroot("systemctl enable systemd-timesyncd")
    # Display manager - provides login screen
    chroot("systemctl enable sddm")
    # Network manager - provides network connectivity
    chroot("systemctl enable NetworkManager")
    # Bluetooth daemon
    chroot("systemctl enable bluetooth")

    # Every graphical host is a Tailscale node. Keep its daemon and node
    # identity available at boot so the tray can manage the local client.
    if hostname in _TAILSCALE_HOSTS:
        chroot("systemctl enable tailscaled.service")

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
    # package-installed only when Proton/QtKeychain dependencies require it;
    # its PAM hooks are removed below so it cannot compete for Secret Service.
    for unit_name in ("gnome-keyring-daemon.socket", "gnome-keyring-daemon.service"):
        unit_path = mask_dir / unit_name
        if unit_path.exists() or unit_path.is_symlink():
            unit_path.unlink()
        unit_path.symlink_to("/dev/null")
    _disable_gnome_keyring_pam_hooks()

    # Keep this file in the clean root with complete, deterministic content.
    # In particular, never inherit a stale "Default Wallet" value such as
    # Default__3_ from a previous interactive session.
    kwallet_config_path = build_path(f"/home/{username}/.config/kwalletrc")
    write_file(kwallet_config_path, _KWALLET_CONFIG)
    chroot(f"chown {username}:{username} /home/{username}/.config/kwalletrc")

    # KWallet's normal first-use flow is graphical.  Use its own PAM startup
    # hand-off to create/unlock the empty canonical wallet while the image is
    # being assembled, so a freshly recreated device never needs a one-time
    # GUI repair. Existing encrypted wallets are preserved by the helper.
    initializer = build_path(_KWALLET_INITIALIZER_TARGET)
    write_file(initializer, _KWALLET_INITIALIZER_SOURCE.read_text(), mode=0o755)
    chroot(
        f"runuser -u {username} -- env HOME=/home/{username} "
        f"XDG_CONFIG_HOME=/home/{username}/.config "
        f"XDG_DATA_HOME=/home/{username}/.local/share "
        "QT_QPA_PLATFORM=offscreen "
        f"dbus-run-session -- {_KWALLET_INITIALIZER_TARGET} --initialize"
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


def _disable_gnome_keyring_pam_hooks() -> None:
    """Leave KWallet as the only Secret Service provider for SDDM sessions."""
    for service in ("sddm", "sddm-autologin"):
        pam_path = build_path(f"/etc/pam.d/{service}")
        if not pam_path.is_file():
            continue

        content = pam_path.read_text()
        filtered = "".join(
            line
            for line in content.splitlines(keepends=True)
            if "pam_gnome_keyring.so" not in line
        )
        if filtered != content:
            write_file(pam_path, filtered)

from config.hosts import HOSTS, TAILSCALE_HOSTS
from config.loader import load_config
from util.shell import PROJECT_ROOT, chroot, remove_path, user_home, write_file, build_path, HostName


# ML-DSA-44 + Ed25519 first: Ed25519 alone is likely weakened (256-bit curves,
# the NSA's post-quantum advisory of December 2026). Ed25519 stays for clients
# without ML-DSA (OpenSSH before 10.6).
_SSH_HOST_KEYS = {
    "mldsa44-ed25519": "/var/lib/x86-64-setup-ssh/ssh_host_mldsa44_ed25519_key",
    "ed25519": "/var/lib/x86-64-setup-ssh/ssh_host_ed25519_key",
}
_KWALLET_INITIALIZER_SOURCE = PROJECT_ROOT / "config/app/KWallet/initialize.py"
_KWALLET_INITIALIZER_TARGET = "/usr/local/libexec/x86-64-setup-kwallet"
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


#: Headscale's tailnet (100.64.0.0/10 in config/app/Headscale/config.yaml): only
#: this setup's own devices have addresses there.
_TAILNET_PATTERN = "100.64.*"


def _own_ssh_hosts() -> list[str]:
    """ssh_config Host patterns for the four machines: names, the tailnet and
    the direct links between them."""
    links = []
    for host in HOSTS:
        link = load_config(host).llm_direct_link
        if link:
            links.append(link["address"].split("/")[0])
    return [*HOSTS, _TAILNET_PATTERN, *sorted(links)]


def direct_link_ssh(hostname: HostName) -> str | None:
    """~/.ssh/config.d/direct-link (included by config/home/.ssh/config, before its Host entries): the
    machines at the other end of this one's direct cable (config/system/llm_direct_link) reached over it while
    this one has its address on it (the cable plugged in and up), else as before (the tailnet). Over it SSH
    alone encrypts (not Tailscale too), with AES, which the processors do in hardware: a game copied by the
    Digital Play Interface (rsync over SSH) comes at 230 MB/s instead of 131 over Wi-Fi. None: no cable."""
    own = load_config(hostname).llm_direct_link if hostname in HOSTS else None
    if own is None:
        return None
    own_address = own["address"].split("/")[0]
    blocks = []
    for peer in HOSTS:
        link = load_config(peer).llm_direct_link if peer != hostname else None
        if link is None:
            continue
        blocks.append(
            f'Match originalhost {peer} exec "ip -4 -o address show to {own_address} | grep -q ."\n'
            f"  HostName {link['address'].split('/')[0]}\n"
            f"  HostKeyAlias {peer}\n"
            "  Ciphers aes128-gcm@openssh.com,chacha20-poly1305@openssh.com\n"
        )
    return "".join(blocks) or None


def i_enable_services(username: str, hostname: HostName) -> None:
    """Enable core systemd services."""
    # OpenSSH server - accept remote connections on every installed host.
    # sshd.service pulls in sshdgenkeys.service, which makes each host key once:
    # they are in a persistent directory, as /etc/ssh is new at every boot.
    write_file(
        build_path("/etc/ssh/sshd_config.d/10-x86-64-setup-host-key.conf"),
        "".join(f"HostKey {key}\n" for key in _SSH_HOST_KEYS.values()),
    )
    # The client verifies these machines by their ML-DSA key (OpenSSH lists it
    # after Ed25519). Only these: a HostKeyAlgorithms setting stops OpenSSH
    # from preferring the key it already knows, so a server that adds an
    # ML-DSA key would show "host key changed" to a client that knows only its
    # Ed25519 key. Other servers keep OpenSSH's default.
    write_file(
        build_path("/etc/ssh/ssh_config.d/10-x86-64-setup-post-quantum.conf"),
        f"Host {' '.join(_own_ssh_hosts())}\n"
        "  HostKeyAlgorithms ^ssh-mldsa44-ed25519-cert,ssh-mldsa44-ed25519\n",
    )
    # The other end of the direct cable, over it while it's up
    link_config = direct_link_ssh(hostname)
    if link_config is not None:
        ssh_dir = f"/home/{username}/.ssh"
        write_file(build_path(f"{ssh_dir}/config.d/direct-link"), link_config, mode=0o644)
        chroot(f"chown -R {username}:{username} {ssh_dir}/config.d")
    # Drop a client that stopped answering after 90 s: a phone that loses its
    # network would otherwise keep holding its reverse-forwarded port.
    write_file(
        build_path("/etc/ssh/sshd_config.d/11-x86-64-setup-keepalive.conf"),
        "ClientAliveInterval 30\nClientAliveCountMax 3\n",
    )
    # Keys only (config/home/.ssh/authorized_keys): a password can be guessed by
    # anyone who reaches the port. The firewall lets SSH in only through the
    # tailnet and the direct link (config/system/firewall/firewall.nft).
    write_file(
        build_path("/etc/ssh/sshd_config.d/12-x86-64-setup-keys-only.conf"),
        "PasswordAuthentication no\nKbdInteractiveAuthentication no\n",
    )
    write_file(
        build_path("/etc/systemd/system/sshdgenkeys.service.d/10-x86-64-setup.conf"),
        "[Unit]\n"
        "# Empty first: without the package's own conditions and command.\n"
        "# Runs when any key is missing.\n"
        "ConditionPathExists=\n"
        + "".join(f"ConditionPathExists=|!{key}\n" for key in _SSH_HOST_KEYS.values())
        + "\n"
        "[Service]\n"
        "ExecStart=\n"
        "# ssh-keygen refuses to overwrite a key that exists (exit 1): '-' ignores it.\n"
        + "".join(
            f"ExecStart=-/usr/bin/ssh-keygen -q -t {kind} -N '' -C '' -f {key}\n"
            for kind, key in _SSH_HOST_KEYS.items()
        ),
    )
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
    if hostname in TAILSCALE_HOSTS:
        chroot("systemctl enable tailscaled.service")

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
        remove_path(unit_path)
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

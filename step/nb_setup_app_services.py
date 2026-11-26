import hashlib
import logging
import urllib.request

from config.hosts import FORTICLIENT_HOSTS, TAILSCALE_HOSTS
from util.shell import (
    PROJECT_ROOT,
    HostName,
    build_path,
    chroot,
    copy_project_file,
    enable_unit,
    remove_path,
    user_home,
    write_file,
)

logger = logging.getLogger(__name__)


def install_apollo_service(
    username: str,
    output_name: str | None = None,
) -> None:
    """Run Apollo with host DRM access and start it with the desktop session."""
    dropin_path = build_path(
        "/etc/systemd/user/apollo.service.d/10-kms.conf"
    )
    remove_path(build_path("/etc/systemd/user/apollo.service.d/10-bwrap.conf"))

    output_environment = (
        f"Environment=APOLLO_OUTPUT_NAME={output_name}\n"
        if output_name is not None
        else ""
    )
    dropin = f"""[Service]
ExecStart=
{output_environment}# KMS capture needs the host namespace; the Apollo executable owns only the
# cap_sys_admin file capability required by its DRM capture path.
ExecStart=/usr/bin/newgrp input -c /usr/local/bin/x86-64-setup-apollo
"""
    write_file(dropin_path, dropin)

    wants_path = user_home(username) / (
        ".config/systemd/user/xdg-desktop-autostart.target.wants/"
        "apollo.service"
    )
    wants_path.parent.mkdir(parents=True, exist_ok=True)
    remove_path(wants_path)
    wants_path.symlink_to("/usr/lib/systemd/user/apollo.service")


def disable_forticlient_autostart(hostname: HostName) -> None:
    """Keep FortiClient installed but require an explicit user launch.

    The AUR package's post-install hook creates a system-wide autostart
    symlink for its tray launcher. FortiClient should be entirely manual on
    these hosts, so remove both possible vendor entries after package setup.
    """
    if hostname not in FORTICLIENT_HOSTS:
        return

    for filename in ("Fortitray.desktop", "Fortivpn.desktop"):
        remove_path(build_path(f"/etc/xdg/autostart/{filename}"))


def install_forticlient_wrapper(hostname: HostName) -> None:
    """Install the manual launcher and its sandbox pkexec bridge."""
    wrapper_path = build_path("/usr/local/bin/x86-64-setup-forticlient")
    pkexec_bridge_path = build_path(
        "/usr/local/bin/x86-64-setup-forticlient-pkexec"
    )
    if hostname not in FORTICLIENT_HOSTS:
        remove_path(wrapper_path, pkexec_bridge_path)
        return

    wrapper_src = PROJECT_ROOT / "app/FortiClient.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)
    pkexec_bridge_src = PROJECT_ROOT / "app/FortiClientPkexec.sh"
    write_file(pkexec_bridge_path, pkexec_bridge_src.read_text(), mode=0o755)


def install_tailscaled_wrapper(hostname: HostName) -> None:
    """Install the Tailscale bubblewrap launcher and service drop-in."""
    wrapper_path = build_path("/usr/local/bin/x86-64-setup-tailscaled")
    dropin_path = build_path(
        "/etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
    )

    if hostname not in TAILSCALE_HOSTS:
        remove_path(wrapper_path, dropin_path)
        return

    wrapper_src = PROJECT_ROOT / "app/Tailscale.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)

    # tailscaled must retain the host network namespace and the two
    # capabilities needed for its kernel TUN interface and routes. The
    # wrapper drops every other capability from the daemon itself.
    dropin = """[Service]
ExecStart=
ExecStart=/usr/local/bin/x86-64-setup-tailscaled
NotifyAccess=all
NoNewPrivileges=true
ProtectHome=true
ProtectSystem=strict
PrivateTmp=true
ReadWritePaths=/var/lib/tailscale /run/tailscale
RestrictNamespaces=
RestrictNamespaces=mnt pid ipc uts cgroup
SystemCallFilter=
SystemCallFilter=@system-service @chown @mount @process
"""
    write_file(dropin_path, dropin)


def install_tailscale_systray(username: str, hostname: HostName) -> None:
    """Install the Tailscale tray after the graphical session starts."""
    home = user_home(username)
    wrapper_path = build_path("/usr/local/bin/x86-64-setup-tailscale-systray")
    service_path = build_path("/etc/systemd/user/tailscale-systray.service")
    wants_path = build_path(
        "/etc/systemd/user/graphical-session.target.wants/"
        "tailscale-systray.service"
    )
    legacy_global_wants_path = build_path(
        "/etc/systemd/user/default.target.wants/tailscale-systray.service"
    )
    legacy_home_service_path = home / ".config/systemd/user/tailscale-systray.service"
    legacy_home_wants_path = home / (
        ".config/systemd/user/default.target.wants/tailscale-systray.service"
    )
    legacy_autostart_path = home / ".config/autostart/tailscale-systray.desktop"

    legacy_paths = (
        legacy_global_wants_path,
        legacy_home_service_path,
        legacy_home_wants_path,
        legacy_autostart_path,
    )

    if hostname not in TAILSCALE_HOSTS:
        remove_path(wrapper_path, service_path, wants_path, *legacy_paths)
        return

    wrapper_src = PROJECT_ROOT / "app/TailscaleSystray.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)
    service_src = PROJECT_ROOT / (
        "home_file/desktop/.config/systemd/user/tailscale-systray.service"
    )
    write_file(service_path, service_src.read_text())

    enable_unit(
        build_path("/etc/systemd/user"),
        "graphical-session.target",
        "tailscale-systray.service",
    )

    # The user manager starts graphical-session.target after KDE imports the
    # display and session-D-Bus environment. Remove older early-start and XDG
    # autostart entries so the tray is not launched before that handoff or
    # launched twice.
    remove_path(*legacy_paths)


def setup_jellyfin(username: str) -> None:
    """Setup Jellyfin media server as a systemd user service."""
    home = user_home(username)

    # Create systemd user service for Jellyfin server (runs in podman container)
    service_content = """[Unit]
Description=Jellyfin Media Server
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/x86-64-setup-jellyfin
ExecStop=podman stop jellyfin
Restart=on-failure
RestartSec=5
TimeoutStartSec=120

[Install]
WantedBy=default.target
"""

    service_path = home / ".config/systemd/user/jellyfin.service"
    write_file(service_path, service_content)

    enable_unit(home / ".config/systemd/user", "default.target", "jellyfin.service")

    # Its watch history, collections, art and settings as plain files in Proton Drive
    # (config/jellyfin/jellyfin_mirror.py; the launcher runs its `prepare` first)
    copy_project_file(
        "config/jellyfin/jellyfin_mirror.py",
        build_path("/usr/local/bin/x86-64-setup-jellyfin-mirror"),
        mode=0o755,
    )
    mirror_content = """[Unit]
Description=Mirror Jellyfin's state into Proton Drive
After=jellyfin.service x86-64-setup-proton-drive-ready.service
# Not BindsTo: Jellyfin starts before the login, and would pull Proton Drive in
# while its sign-in (in the wallet) is still locked.
PartOf=jellyfin.service x86-64-setup-proton-drive-ready.service
Requisite=x86-64-setup-proton-drive-ready.service

[Service]
Type=simple
ExecStart=/usr/local/bin/x86-64-setup-jellyfin-mirror run
Restart=on-failure
RestartSec=60

[Install]
WantedBy=jellyfin.service x86-64-setup-proton-drive-ready.service
"""
    write_file(home / ".config/systemd/user/jellyfin-mirror.service", mirror_content)
    # Also when Proton Drive is mounted: at login Jellyfin is often there first.
    for target in ("jellyfin.service", _PROTON_DRIVE_READY):
        enable_unit(home / ".config/systemd/user", target, "jellyfin-mirror.service")

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")


_PROTON_DRIVE_READY = "x86-64-setup-proton-drive-ready.service"


def setup_syncthing(username: str) -> None:
    """Run Syncthing as a sandboxed user service, with its tray icon (desktop only)."""
    units = {
        "x86-64-setup-syncthing.service": _PROTON_DRIVE_READY,
        "x86-64-setup-syncthing-configure.service": _PROTON_DRIVE_READY,
        "x86-64-setup-syncthingtray.service": "graphical-session.target",
    }
    for unit, target in units.items():
        copy_project_file(
            f"config/syncthing/{unit}", build_path(f"/etc/systemd/user/{unit}")
        )
        enable_unit(build_path("/etc/systemd/user"), target, unit)
    copy_project_file(
        "config/syncthing/syncthing_configure.py",
        build_path("/usr/local/bin/x86-64-setup-syncthing-configure"),
        mode=0o755,
    )
    # Their keys, device ID, folder list and tray settings: ~/app is kept
    # across reboots.
    for app_home in ("Syncthing", "SyncthingTray"):
        (user_home(username) / f"app/{app_home}").mkdir(parents=True, exist_ok=True)
        chroot(f"chown {username}:{username} /home/{username}/app/{app_home}")


def setup_forwarded_port() -> None:
    """Proton VPN's forwarded port for Nicotine+ and qBittorrent."""
    copy_project_file(
        "config/forwarded_port/forwarded_port.py",
        build_path("/usr/local/bin/x86-64-setup-forwarded-port"),
        mode=0o755,
    )
    unit = "x86-64-setup-forwarded-port.service"
    copy_project_file(
        f"config/forwarded_port/{unit}", build_path(f"/etc/systemd/user/{unit}")
    )
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


def setup_proton_drive() -> None:
    """Mount Proton Drive at ~/cloud/Proton Drive in the desktop session.

    Not sandboxed: a FUSE mount made in a private namespace would be invisible
    to every other program.
    """
    copy_project_file(
        "config/proton_drive/10-x86-64-setup.conf",
        build_path("/etc/systemd/user/proton-drive.service.d/10-x86-64-setup.conf"),
    )
    copy_project_file(
        "config/git_hooks/pre-push",
        build_path("/usr/local/lib/x86-64-setup/git-hooks/pre-push"),
        mode=0o755,
    )
    # Root may read the mount too (nobody else): a build runs as root from the
    # checkout in it. Our client asks for that where this line allows it.
    write_file(build_path("/etc/fuse.conf"), "user_allow_other\n")
    copy_project_file(
        "config/proton_drive/wait_for_network.sh",
        build_path("/usr/local/bin/x86-64-setup-proton-drive-wait"),
        mode=0o755,
    )
    copy_project_file(
        f"config/proton_drive/{_PROTON_DRIVE_READY}",
        build_path(f"/etc/systemd/user/{_PROTON_DRIVE_READY}"),
    )
    # The unit is the package's own, hence no enable_unit (its link would
    # point into /etc).
    wants = build_path(
        "/etc/systemd/user/graphical-session.target.wants/proton-drive.service"
    )
    wants.parent.mkdir(parents=True, exist_ok=True)
    remove_path(wants)
    wants.symlink_to("/usr/lib/systemd/user/proton-drive.service")


# Headscale is not in Arch's repositories (the AUR has only a stale -git
# recipe): the upstream release binary is pinned here. To move to a newer
# release, read its changelog, then change both lines (sha256 from the
# release's checksums.txt).
HEADSCALE_VERSION = "0.29.7"
HEADSCALE_SHA256 = "e827fc9b12d958bc95b081c4401dd63f8e0471d025b45b508535a920532150a8"
_HEADSCALE_URL = (
    "https://github.com/juanfont/headscale/releases/download/"
    f"v{HEADSCALE_VERSION}/headscale_{HEADSCALE_VERSION}_linux_amd64"
)
PORKBUN_KEY = PROJECT_ROOT / "secrets/porkbun_api.json"


def _download_headscale() -> bytes:
    request = urllib.request.Request(
        _HEADSCALE_URL, headers={"User-Agent": "x86-64-setup"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        binary = response.read()
    digest = hashlib.sha256(binary).hexdigest()
    if digest != HEADSCALE_SHA256:
        raise RuntimeError(
            f"headscale {HEADSCALE_VERSION}: sha256 {digest}, expected {HEADSCALE_SHA256}"
        )
    return binary


def setup_headscale() -> None:
    """This tailnet's own coordination server, reached from the internet (desktop only).

    See config/headscale/config.yaml for how it is reached. Its state (keys,
    devices, certificate) is persisted as /var/lib/private/headscale.
    """
    binary = build_path("/usr/local/bin/headscale")
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(_download_headscale())
    binary.chmod(0o755)
    copy_project_file(
        "config/headscale/config.yaml", build_path("/etc/headscale/config.yaml")
    )
    copy_project_file(
        "config/headscale/headscale_ddns.py",
        build_path("/usr/local/bin/x86-64-setup-headscale-ddns"),
        mode=0o755,
    )
    copy_project_file(
        "config/desktop/NetworkManager/dispatcher.d/90-headscale-return-route",
        build_path("/etc/NetworkManager/dispatcher.d/90-headscale-return-route"),
        mode=0o755,
    )
    units = {
        "x86-64-setup-headscale.service": "multi-user.target",
        "x86-64-setup-headscale-ddns.service": None,
        "x86-64-setup-headscale-ddns.timer": "timers.target",
    }
    for unit, target in units.items():
        copy_project_file(
            f"config/headscale/{unit}", build_path(f"/etc/systemd/system/{unit}")
        )
        if target:
            enable_unit(build_path("/etc/systemd/system"), target, unit)
    # Porkbun's API key, for the DNS record (git-ignored, synced by Proton Drive).
    if PORKBUN_KEY.is_file():
        write_file(
            build_path("/etc/x86-64-setup/porkbun_api.json"),
            PORKBUN_KEY.read_text(),
            mode=0o600,
        )
    else:
        logger.warning("%s missing: Headscale's DNS record will not be updated", PORKBUN_KEY)

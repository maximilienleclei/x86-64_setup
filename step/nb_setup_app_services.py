import logging
from pathlib import Path

from util.shell import chroot, write_file, build_path, user_home, HostName

logger = logging.getLogger(__name__)

_FORTICLIENT_HOSTS = {"desktop", "macbook", "legion"}
_TAILSCALE_HOSTS = {"desktop", "macbook", "deck", "legion"}
_ONE_PACE_LIBRARY_RELATIVE_PATH = (
    "mnt/SATA_HDD_8000GB/watch#content/"
    "animated_japanese_series/One Pace"
)


def _install_apollo_service(
    username: str,
    output_name: str | None = None,
) -> None:
    """Run Apollo with host DRM access and start it with the desktop session."""
    dropin_path = build_path(
        "/etc/systemd/user/apollo.service.d/10-kms.conf"
    )
    legacy_dropin_path = build_path(
        "/etc/systemd/user/apollo.service.d/10-bwrap.conf"
    )
    if legacy_dropin_path.exists() or legacy_dropin_path.is_symlink():
        legacy_dropin_path.unlink()

    output_environment = (
        f"Environment=APOLLO_OUTPUT_NAME={output_name}\n"
        if output_name is not None
        else ""
    )
    dropin = f"""[Service]
ExecStart=
{output_environment}# KMS capture needs the host namespace; the Apollo executable owns only the
# cap_sys_admin file capability required by its DRM capture path.
ExecStart=/usr/bin/newgrp input -c /usr/local/bin/arch-setup-apollo
"""
    write_file(dropin_path, dropin)

    wants_path = user_home(username) / (
        ".config/systemd/user/xdg-desktop-autostart.target.wants/"
        "apollo.service"
    )
    wants_path.parent.mkdir(parents=True, exist_ok=True)
    if wants_path.exists() or wants_path.is_symlink():
        wants_path.unlink()
    wants_path.symlink_to("/usr/lib/systemd/user/apollo.service")


def _disable_forticlient_autostart(hostname: HostName) -> None:
    """Keep FortiClient installed but require an explicit user launch.

    The AUR package's post-install hook creates a system-wide autostart
    symlink for its tray launcher. FortiClient should be entirely manual on
    these hosts, so remove both possible vendor entries after package setup.
    """
    if hostname not in _FORTICLIENT_HOSTS:
        return

    for filename in ("Fortitray.desktop", "Fortivpn.desktop"):
        autostart_path = build_path(f"/etc/xdg/autostart/{filename}")
        if autostart_path.exists() or autostart_path.is_symlink():
            autostart_path.unlink()


def _install_forticlient_wrapper(hostname: HostName) -> None:
    """Install the manual launcher and its sandbox pkexec bridge."""
    wrapper_path = build_path("/usr/local/bin/arch-setup-forticlient")
    pkexec_bridge_path = build_path(
        "/usr/local/bin/arch-setup-forticlient-pkexec"
    )
    if hostname not in _FORTICLIENT_HOSTS:
        for path in (wrapper_path, pkexec_bridge_path):
            if path.exists() or path.is_symlink():
                path.unlink()
        return

    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/FortiClient.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)
    pkexec_bridge_src = project_root / "app/FortiClientPkexec.sh"
    write_file(pkexec_bridge_path, pkexec_bridge_src.read_text(), mode=0o755)


def _install_tailscaled_wrapper(hostname: HostName) -> None:
    """Install the Tailscale bubblewrap launcher and service drop-in."""
    wrapper_path = build_path("/usr/local/bin/arch-setup-tailscaled")
    dropin_path = build_path(
        "/etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
    )

    if hostname not in _TAILSCALE_HOSTS:
        for path in (wrapper_path, dropin_path):
            if path.exists() or path.is_symlink():
                path.unlink()
        return

    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/Tailscale.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)

    # tailscaled must retain the host network namespace and the two
    # capabilities needed for its kernel TUN interface and routes. The
    # wrapper drops every other capability from the daemon itself.
    dropin = """[Service]
ExecStart=
ExecStart=/usr/local/bin/arch-setup-tailscaled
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


def _install_tailscale_systray(username: str, hostname: HostName) -> None:
    """Install the Tailscale tray after the graphical session starts."""
    home = user_home(username)
    wrapper_path = build_path("/usr/local/bin/arch-setup-tailscale-systray")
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

    if hostname not in _TAILSCALE_HOSTS:
        for path in (wrapper_path, service_path, wants_path, *legacy_paths):
            if path.exists() or path.is_symlink():
                path.unlink()
        return

    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/TailscaleSystray.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)
    service_src = project_root / (
        "home_file/desktop/.config/systemd/user/tailscale-systray.service"
    )
    write_file(service_path, service_src.read_text())

    wants_path.parent.mkdir(parents=True, exist_ok=True)
    if wants_path.exists() or wants_path.is_symlink():
        wants_path.unlink()
    wants_path.symlink_to("../tailscale-systray.service")

    # The user manager starts graphical-session.target after KDE imports the
    # display and session-D-Bus environment. Remove older early-start and XDG
    # autostart entries so the tray is not launched before that handoff or
    # launched twice.
    for path in legacy_paths:
        if path.exists() or path.is_symlink():
            path.unlink()


def _setup_jellyfin(username: str) -> None:
    """Setup Jellyfin media server as a systemd user service."""
    home = user_home(username)

    # Create systemd user service for Jellyfin server (runs in podman container)
    service_content = f"""[Unit]
Description=Jellyfin Media Server
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/arch-setup-jellyfin
ExecStop=podman stop jellyfin
Restart=on-failure
RestartSec=5
TimeoutStartSec=120

[Install]
WantedBy=default.target
"""

    service_path = home / ".config/systemd/user/jellyfin.service"
    write_file(service_path, service_content)

    # Enable by creating symlink manually (systemctl --user enable doesn't work in chroot)
    wants_dir = home / ".config/systemd/user/default.target.wants"
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "jellyfin.service"
    symlink_path.symlink_to("../jellyfin.service")

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")


def _setup_one_pace_metadata(username: str, hostname: HostName) -> None:
    """Install the metadata-only One Pace watcher on the Jellyfin desktop.

    OnePacerr's normal pipeline is also a downloader/organizer and writes a
    show NFO containing every known arc.  The watcher only writes an episode
    NFO and the season NFO for files that already exist in the library.
    """
    home = user_home(username)
    watcher_path = build_path(
        "/usr/local/libexec/arch-setup-one-pace-metadata.py"
    )
    service_path = home / ".config/systemd/user/one-pace-metadata.service"
    wants_path = home / (
        ".config/systemd/user/default.target.wants/one-pace-metadata.service"
    )

    if hostname != "desktop":
        for path in (watcher_path, service_path, wants_path):
            if path.exists() or path.is_symlink():
                path.unlink()
        return

    project_root = Path(__file__).parent.parent
    watcher_src = project_root / "app/one_pace_metadata.py"
    write_file(watcher_path, watcher_src.read_text(), mode=0o755)

    library_root = f"/home/{username}/{_ONE_PACE_LIBRARY_RELATIVE_PATH}"
    service_content = f'''[Unit]
Description=One Pace metadata sidecar watcher
After=network-online.target jellyfin.service
Wants=network-online.target
RequiresMountsFor="{library_root}"

[Service]
Type=simple
ExecStart=/usr/bin/python3 /usr/local/libexec/arch-setup-one-pace-metadata.py
Environment="ONE_PACE_LIBRARY_ROOT={library_root}"
Environment="ONE_PACE_STATE_DIR=/home/{username}/app/OnePaceMetadata"
Environment=ONE_PACE_API_URL=https://onepacerr.com/api/v1/metadata
Environment="ONE_PACE_SERIES_NAME=One Pace"
Environment=ONE_PACE_JELLYFIN_URL=http://127.0.0.1:8096
Environment=ONE_PACE_POLL_SECONDS=30
Environment=ONE_PACE_STABLE_POLLS=2
ReadWritePaths="{library_root}" "/home/{username}/app/OnePaceMetadata"
ProtectSystem=strict
NoNewPrivileges=true
PrivateTmp=true
Restart=on-failure
RestartSec=15
UMask=0022

[Install]
WantedBy=default.target
'''
    write_file(service_path, service_content)

    wants_path.parent.mkdir(parents=True, exist_ok=True)
    if wants_path.exists() or wants_path.is_symlink():
        wants_path.unlink()
    wants_path.symlink_to("../one-pace-metadata.service")

    # The state directory lives under the user's persistent app tree.  The
    # watcher creates its state file on first start, but materializing the
    # directory here makes ownership explicit in a newly built image.
    (home / "app/OnePaceMetadata").mkdir(parents=True, exist_ok=True)
    chroot(f"chown -R {username}:{username} /home/{username}/app/OnePaceMetadata")
    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")

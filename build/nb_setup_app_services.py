import json
import logging
import re

from config.config import ProtonDriveSetup
from config.hosts import HOSTS, TAILSCALE_HOSTS
from util.login_password import MAIN_CHECKOUT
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


def install_tailscaled_wrapper(hostname: HostName) -> None:
    """Install the Tailscale bubblewrap launcher and service drop-in."""
    wrapper_path = build_path("/usr/local/bin/x86-64-setup-tailscaled")
    dropin_path = build_path(
        "/etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
    )

    if hostname not in TAILSCALE_HOSTS:
        remove_path(wrapper_path, dropin_path)
        return

    wrapper_src = PROJECT_ROOT / "config/app/Tailscale/Tailscale.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)

    # tailscaled must retain the host network namespace and the two
    # capabilities needed for its kernel TUN interface and routes. The
    # wrapper drops every other capability from the daemon itself.
    # RuntimeDirectoryPreserve: /run/tailscale stays when the daemon stops or restarts (the VPN
    # watchdog restarts it), so the tray's sandbox, which binds that folder, keeps seeing the socket
    # (a new folder would leave it on the deleted one); /run is still emptied at every boot.
    dropin = """[Service]
RuntimeDirectoryPreserve=yes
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
    redraw_path = build_path("/usr/local/bin/x86-64-setup-tailscale-systray-redraw")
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
        remove_path(wrapper_path, redraw_path, service_path, wants_path, *legacy_paths)
        return

    wrapper_src = PROJECT_ROOT / "config/app/Tailscale/TailscaleSystray.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)
    copy_project_file("config/app/Tailscale/tailscale_systray_redraw.sh", redraw_path, mode=0o755)
    service_src = PROJECT_ROOT / (
        "config/host/desktop/home/.config/systemd/user/tailscale-systray.service"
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
    # (config/app/Jellyfin/jellyfin_mirror.py; the launcher runs its `prepare` first)
    copy_project_file(
        "config/app/Jellyfin/jellyfin_mirror.py",
        build_path("/usr/local/bin/x86-64-setup-jellyfin-mirror"),
        mode=0o755,
    )
    # The settings this repository keeps, which the mirror puts back whenever Jellyfin's differ
    for name in ("custom.css", "settings.toml"):
        copy_project_file(
            f"config/app/Jellyfin/settings/{name}",
            build_path(f"/usr/local/lib/x86-64-setup/jellyfin/{name}"),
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
    # Also when Proton Drive is ready: at login Jellyfin is often there first.
    for target in ("jellyfin.service", _PROTON_DRIVE_READY):
        enable_unit(home / ".config/systemd/user", target, "jellyfin-mirror.service")
    # Its Atmos entrance, port 8095, for the players on the soundbar: a track's Dolby Atmos version
    # while the rear speakers are on (config/app/Jellyfin/atmos_proxy.py)
    copy_project_file(
        "config/app/Jellyfin/atmos_proxy.py",
        build_path("/usr/local/bin/x86-64-setup-jellyfin-atmos"),
        mode=0o755,
    )
    copy_project_file(
        "config/app/Jellyfin/x86-64-setup-jellyfin-atmos.service",
        home / ".config/systemd/user/x86-64-setup-jellyfin-atmos.service",
    )
    enable_unit(home / ".config/systemd/user", "default.target", "x86-64-setup-jellyfin-atmos.service")
    # Its updates: a daily pull of the image, and a restart when it changed
    # (config/app/Jellyfin/jellyfin_update.sh)
    copy_project_file(
        "config/app/Jellyfin/jellyfin_update.sh",
        build_path("/usr/local/bin/x86-64-setup-jellyfin-update"),
        mode=0o755,
    )
    for unit in ("x86-64-setup-jellyfin-update.service", "x86-64-setup-jellyfin-update.timer"):
        copy_project_file(f"config/app/Jellyfin/{unit}", home / ".config/systemd/user" / unit)
    enable_unit(
        home / ".config/systemd/user", "timers.target", "x86-64-setup-jellyfin-update.timer"
    )

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")


_PROTON_DRIVE_READY = "x86-64-setup-proton-drive-ready.service"
_PROTON_DRIVE_SERVICE = "proton_drive.service"  # The package's own unit (config/app/Proton Drive)


def setup_syncthing(username: str, android_platforms: list[str], chosen: list[str] = ()) -> None:
    """Run Syncthing as a sandboxed user service, with its tray icon (desktop only).
    It sends the game library's android_platforms to the devices (its .stignore there), and of
    the chosen platforms the games this machine keeps (listed in content.chosen)."""
    units = {
        "x86-64-setup-syncthing.service": _PROTON_DRIVE_READY,
        "x86-64-setup-syncthing-configure.service": _PROTON_DRIVE_READY,
        "x86-64-setup-syncthingtray.service": "graphical-session.target",
    }
    for unit, target in units.items():
        copy_project_file(
            f"config/app/Syncthing/{unit}", build_path(f"/etc/systemd/user/{unit}")
        )
        enable_unit(build_path("/etc/systemd/user"), target, unit)
    copy_project_file(
        "config/app/Syncthing/syncthing_configure.py",
        build_path("/usr/local/bin/x86-64-setup-syncthing-configure"),
        mode=0o755,
    )
    # What it shares, as the devices store names (":" as "∶"): Syncthing binds to its instances
    copy_project_file(
        "config/app/Syncthing/colon_view.py",
        build_path("/usr/local/bin/x86-64-setup-syncthing-view"),
        mode=0o755,
    )
    copy_project_file(
        "config/app/Syncthing/x86-64-setup-syncthing-view@.service",
        build_path("/etc/systemd/user/x86-64-setup-syncthing-view@.service"),
    )
    copy_project_file(
        "config/app/Syncthing/RetroArch.stignore",
        build_path("/usr/local/share/x86-64-setup/syncthing/RetroArch.stignore"),
    )
    copy_project_file(
        "config/app/Syncthing/Eden.stignore",
        build_path("/usr/local/share/x86-64-setup/syncthing/Eden.stignore"),
    )
    write_file(
        build_path("/usr/local/share/x86-64-setup/syncthing/content.stignore"),
        "// The game library's platforms the Android devices emulate (config/host/desktop/desktop.toml\n"
        "// android_platforms, and android_platforms_chosen as far as kept here); nothing else of it\n"
        "// is sent, nor Proton Drive's downloads in progress\n"
        ".proton-drive-tmp-*\n"
        + "".join(f"!/{platform}\n" for platform in [*android_platforms, *chosen])
        + "*\n",
    )
    write_file(
        build_path("/usr/local/share/x86-64-setup/syncthing/content.chosen"),
        "".join(f"{platform}\n" for platform in chosen),
    )
    # Syncthing told of each change below its views, which it can't see (syncthing_configure.py --watch)
    copy_project_file("config/app/Syncthing/x86-64-setup-syncthing-scan.service",
                      build_path("/etc/systemd/user/x86-64-setup-syncthing-scan.service"))
    enable_unit(build_path("/etc/systemd/user"), "x86-64-setup-syncthing.service", "x86-64-setup-syncthing-scan.service")
    # Each device's RetroArch playlists, its games by date (the Digital Play Interface's
    # play/android_playlists.py, from the checkout, written again at each change), sent with RetroArch's folder
    copy_project_file("config/app/Syncthing/x86-64-setup-android-playlists.service",
                      build_path("/etc/systemd/user/x86-64-setup-android-playlists.service"))
    enable_unit(build_path("/etc/systemd/user"), "default.target", "x86-64-setup-android-playlists.service")
    # The Android devices' saves recorded in the saves' history as they come (save/retroarch_watch.py)
    copy_project_file("config/app/Syncthing/x86-64-setup-retroarch-watch.service",
                      build_path("/etc/systemd/user/x86-64-setup-retroarch-watch.service"))
    enable_unit(build_path("/etc/systemd/user"), "default.target", "x86-64-setup-retroarch-watch.service")
    # Their keys, device ID, folder list and, in its .config, the tray's
    # settings: ~/app is kept across reboots.
    (user_home(username) / "app/Syncthing").mkdir(parents=True, exist_ok=True)
    chroot(f"chown {username}:{username} /home/{username}/app/Syncthing")


def setup_adb_server() -> None:
    """The sandboxed adb server, which alone holds the devices' key (scrcpy)."""
    unit = "x86-64-setup-adb-server.service"
    copy_project_file(f"config/app/Android Debug Bridge/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "default.target", unit)


_KRDP_SERVICE = "app-org.kde.krdpserver.service"
KRDP_PASSWORD = PROJECT_ROOT / "private/secrets/krdp_password"


def setup_krdp_server(username: str, hostname: HostName) -> None:
    """KRDP, Plasma's RDP server: each machine views and controls the others'
    main screen at 720p (FreeRDP's client, config/app/KRdp/remote_screen.sh), over the
    tailnet only.

    The server starts with the desktop session and accepts the user with a
    password the machines share (private/secrets/krdp_password, git-ignored, synced by
    Proton Drive). The "Remote control <host>" menu entries send it, so there
    is no login to type. config/app/KRdp/krdp_server.sh has the rest.
    """
    if not KRDP_PASSWORD.is_file():
        logger.warning("%s missing: no remote screens", KRDP_PASSWORD)
        return
    write_file(
        build_path("/etc/x86-64-setup/krdp_password"),
        KRDP_PASSWORD.read_text(),
        mode=0o640,
    )
    chroot(f"chown root:{username} /etc/x86-64-setup/krdp_password")
    for script, command in (
        ("krdp_server.sh", "x86-64-setup-krdp-server"),
        ("remote_screen.sh", "x86-64-setup-remote-screen"),
        ("wake_screens.sh", "x86-64-setup-wake-screens"),
    ):
        copy_project_file(
            f"config/app/KRdp/{script}", build_path(f"/usr/local/bin/{command}"), mode=0o755
        )
    copy_project_file(
        "config/app/KRdp/10-x86-64-setup.conf",
        build_path(f"/etc/systemd/user/{_KRDP_SERVICE}.d/10-x86-64-setup.conf"),
    )
    # The unit is the package's (its preset disables it), so the link that
    # `systemctl --global enable` would write points into /usr/lib.
    link = build_path(f"/etc/systemd/user/plasma-workspace.target.wants/{_KRDP_SERVICE}")
    link.parent.mkdir(parents=True, exist_ok=True)
    remove_path(link)
    link.symlink_to(f"/usr/lib/systemd/user/{_KRDP_SERVICE}")

    # What System Settings' Remote Desktop page shows. Its changes do not
    # last: the home directory is rebuilt at every boot.
    certificates = f"/home/{username}/.local/share/krdpserver"
    for key, value in (
        ("Autostart", "true"),
        # The stream's quality ceiling (KRDP adapts below it; its default is
        # 75): lighter to encode for the slower machines, which stream their
        # main screen whatever the client's 720p window.
        ("Quality", "50"),
        ("Certificate", f"{certificates}/krdp.crt"),
        ("CertificateKey", f"{certificates}/krdp.key"),
    ):
        chroot(
            f"sudo -u {username} kwriteconfig6 --file krdpserverrc "
            f"--group General --key {key} {value}"
        )

    for other in HOSTS:
        if other == hostname:
            continue
        write_file(
            build_path(f"/usr/local/share/applications/x86-64-setup-remote-screen-{other}.desktop"),
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name=Remote control {other}\n"
            f"Comment=KRDP: shows and controls {other}'s screen from this computer\n"
            f"Exec=/usr/local/bin/x86-64-setup-remote-screen {other}\n"
            "Icon=krdc\n"
            "Terminal=false\n"
            "Categories=Network;RemoteAccess;\n"
            "Keywords=rdp;krdp;freerdp;remote;desktop;screen;\n",
        )

def setup_proton_pass_tray() -> None:
    """Proton Pass starts at login once Proton VPN is connected, and in its tray
    rather than with its window open (home_file's autostart entry runs
    config/app/Proton Pass/start_in_tray.sh)."""
    copy_project_file(
        "config/app/Proton Pass/start_in_tray.sh",
        build_path("/usr/local/bin/x86-64-setup-proton-pass-tray"),
        mode=0o755,
    )
    copy_project_file(
        "config/app/Proton Pass/to_tray.js",
        build_path("/usr/local/lib/x86-64-setup/proton_pass_to_tray.js"),
    )

def setup_forwarded_port() -> None:
    """Proton VPN's forwarded port for Nicotine+ and qBittorrent."""
    copy_project_file(
        "config/service/forwarded_port/forwarded_port.py",
        build_path("/usr/local/bin/x86-64-setup-forwarded-port"),
        mode=0o755,
    )
    unit = "x86-64-setup-forwarded-port.service"
    copy_project_file(
        f"config/service/forwarded_port/{unit}", build_path(f"/etc/systemd/user/{unit}")
    )
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


NICOTINE_WIREGUARD = PROJECT_ROOT / "private/secrets/nicotine_wireguard.conf"


def setup_nicotine_tunnel() -> None:
    """Nicotine+'s own Proton VPN tunnel: the port it forwards is Nicotine+'s, the main
    connection's qBittorrent's, both open at once (config/app/Nicotine+/tunnel.sh).

    Its WireGuard configuration is one Proton's site made for it (a P2P server, NAT-PMP on), kept in
    private/secrets/nicotine_wireguard.conf (git-ignored, synced by Proton Drive). Without it
    Nicotine+ shares the main connection's port with qBittorrent, as on the other machines.
    """
    if not NICOTINE_WIREGUARD.is_file():
        logger.warning("%s missing: Nicotine+ shares the VPN's port with qBittorrent", NICOTINE_WIREGUARD)
        return
    # wg-quick names the interface after the file.
    write_file(build_path("/etc/x86-64-setup/wg-nicotine.conf"), NICOTINE_WIREGUARD.read_text(), mode=0o600)
    copy_project_file("config/app/Nicotine+/resolv.conf", build_path("/etc/x86-64-setup/nicotine-resolv.conf"))
    for script, command in (
        ("tunnel.sh", "x86-64-setup-nicotine-tunnel"),
        ("netns.sh", "x86-64-setup-nicotine-netns"),
    ):
        copy_project_file(f"config/app/Nicotine+/{script}", build_path(f"/usr/local/bin/{command}"), mode=0o755)
    unit = "x86-64-setup-nicotine-tunnel.service"
    copy_project_file(f"config/app/Nicotine+/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    enable_unit(build_path("/etc/systemd/system"), "multi-user.target", unit)
    unit = "x86-64-setup-nicotine-port.service"
    copy_project_file(f"config/app/Nicotine+/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


def setup_vpn_watchdog() -> None:
    """Restart Proton VPN's app when its connection hangs (config/app/Proton VPN/vpn_watchdog.py)."""
    copy_project_file(
        "config/app/Proton VPN/vpn_watchdog.py",
        build_path("/usr/local/bin/x86-64-setup-vpn-watchdog"),
        mode=0o755,
    )
    unit = "x86-64-setup-vpn-watchdog.service"
    copy_project_file(f"config/app/Proton VPN/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


def setup_qbittorrent_moves() -> None:
    """Point qBittorrent at the games the Digital Play Interface moved: each machine its own
    qBittorrent (each has its own torrents), from the notes left in ~/app/qBittorrent/moves."""
    copy_project_file(
        "config/app/qBittorrent/follow_moves.py",
        build_path("/usr/local/bin/x86-64-setup-qbittorrent-moves"),
        mode=0o755,
    )
    for unit in ("x86-64-setup-qbittorrent-moves.service", "x86-64-setup-qbittorrent-moves.path"):
        copy_project_file(
            f"config/app/qBittorrent/{unit}", build_path(f"/etc/systemd/user/{unit}")
        )
    enable_unit(build_path("/etc/systemd/user"), "default.target", "x86-64-setup-qbittorrent-moves.path")


def setup_steam_updates() -> None:
    """Each machine brings its own copies of a Steam game to the build an Update asked for on any machine, the Digital
    Play Interface open or not (its play/steam_catchup.py, from the checkout)."""
    unit = "x86-64-setup-steam-updates.service"
    copy_project_file(f"config/app/Digital Play Interface/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "default.target", unit)


def setup_qbittorrent_speed() -> None:
    """qBittorrent's speeds follow the disks: nothing moves while the hard drives' upkeep works or Jellyfin
    plays, otherwise 8 MB/s up and downloads unlimited (config/app/qBittorrent/transfer_speed.py)."""
    copy_project_file(
        "config/app/qBittorrent/transfer_speed.py",
        build_path("/usr/local/bin/x86-64-setup-qbittorrent-speed"),
        mode=0o755,
    )
    unit = "x86-64-setup-qbittorrent-speed.service"
    copy_project_file(f"config/app/qBittorrent/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "default.target", unit)


def setup_proton_drive(setup: ProtonDriveSetup, username: str) -> None:
    """Sync Proton Drive both ways with the home folder in the desktop session.

    Its folder is the home, of which only `setup.sync_only`'s top-level folders
    sync (~/consume, ~/exist, ~/produce); in `setup.frozen`'s folders only the
    entries the cloud has sync, those a machine adds staying on it unless
    `proton_drive publish` sends one of `setup.publishable`'s folders. A plain
    folder of real files (the package has no FUSE helper), with only what
    `setup.include` names (Proton Drive paths, with everything in them, the
    first time; `setup.always` at every run) and the `setup.listed` catalogues'
    entries that something includes: the rest is never downloaded, not even by
    the first sync (config/app/Proton Drive/system/proton_drive_ready.py).
    """
    copy_project_file(
        "config/app/Proton Drive/system/10-x86-64-setup.conf",
        build_path(f"/etc/systemd/user/{_PROTON_DRIVE_SERVICE}.d/10-x86-64-setup.conf"),
    )
    copy_project_file(
        "config/setup/git_hooks/pre-push",
        build_path("/usr/local/lib/x86-64-setup/git-hooks/pre-push"),
        mode=0o755,
    )
    for script, command in (
        ("wait_for_network.sh", "x86-64-setup-proton-drive-wait"),
        ("first_run.sh", "x86-64-setup-proton-drive-first-run"),
        ("proton_drive_ready.py", "x86-64-setup-proton-drive-ready"),
        ("unsnapshot.py", "x86-64-setup-proton-drive-unsnapshot"),
    ):
        copy_project_file(
            f"config/app/Proton Drive/system/{script}",
            build_path(f"/usr/local/bin/{command}"),
            mode=0o755,
        )
    for name, paths in (("include", setup.include), ("listed", setup.listed), ("always", setup.always),
                        ("unsnapshotted", setup.unsnapshotted)):
        write_file(
            build_path(f"/etc/x86-64-setup/proton-drive-{name}"),
            "".join(f"{path}\n" for path in paths),
        )
    # The folder and its scope for the user's whole session (the service, and the
    # proton_drive command typed in a terminal, which must agree with it)
    write_file(
        build_path("/etc/environment.d/60-x86-64-setup-proton-drive.conf"),
        "# Proton Drive's folder and what of it syncs (build/nb_setup_app_services.py)\n"
        f"PROTON_DRIVE_SYNC_DIR=/home/{username}\n"
        f"PROTONDRIVE_SYNC_ONLY={','.join(setup.sync_only)}\n"
        f"PROTONDRIVE_FROZEN={','.join(setup.frozen)}\n"
        f"PROTONDRIVE_PUBLISHABLE={','.join(setup.publishable)}\n"
        f"PROTONDRIVE_MOUNTED={','.join(setup.mounted)}\n",
    )
    copy_project_file(
        f"config/app/Proton Drive/system/{_PROTON_DRIVE_READY}",
        build_path(f"/etc/systemd/user/{_PROTON_DRIVE_READY}"),
    )
    # The unit is the package's own, hence no enable_unit (its link would
    # point into /etc). The session starts it rather than default.target, as
    # its [Install] says: the first keyring call needs the display.
    wants = build_path(
        f"/etc/systemd/user/graphical-session.target.wants/{_PROTON_DRIVE_SERVICE}"
    )
    wants.parent.mkdir(parents=True, exist_ok=True)
    remove_path(wants)
    wants.symlink_to(f"/usr/lib/systemd/user/{_PROTON_DRIVE_SERVICE}")



GIT_REMOTES = MAIN_CHECKOUT / "private/secrets/git_remotes"


def setup_git_checkouts() -> None:
    """Git checkouts in Proton Drive get their .git back (Proton Drive never syncs
    it): every machine records its checkouts' remotes in private/secrets/git_remotes/ and
    restores those some machine recorded (config/service/git_checkouts/git_checkouts.py)."""
    copy_project_file(
        "config/service/git_checkouts/git_checkouts.py",
        build_path("/usr/local/bin/x86-64-setup-git-checkouts"),
        mode=0o755,
    )
    write_file(
        build_path("/etc/x86-64-setup/git-checkouts"),
        json.dumps({"records": str(GIT_REMOTES)}, indent=1) + "\n",
    )
    unit = "x86-64-setup-git-checkouts.service"
    copy_project_file(f"config/service/git_checkouts/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), _PROTON_DRIVE_READY, unit)


def setup_controller_close() -> None:
    """Start + Select on any controller closes the window in front, as Alt+F4 does, and Home opens the Digital
    Play Interface, fullscreen, or brings it to the front (config/service/controller_close/controller_close.py),
    with every Plasma session."""
    copy_project_file(
        "config/service/controller_close/controller_close.py",
        build_path("/usr/local/bin/x86-64-setup-controller-close"),
        mode=0o755,
    )
    copy_project_file(
        "config/service/controller_close/close_window.js",
        build_path("/usr/local/lib/x86-64-setup/controller_close_window.js"),
    )
    copy_project_file(
        "config/service/controller_close/raise_interface.js",
        build_path("/usr/local/lib/x86-64-setup/controller_raise_interface.js"),
    )
    unit = "x86-64-setup-controller-close.service"
    copy_project_file(f"config/service/controller_close/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "plasma-workspace.target", unit)


def setup_tv_screensaver() -> None:
    """While the Sony TV is plugged in, an idle machine shows Commons' Featured pictures, Quality and
    Valued images instead of turning its screen off (config/service/tv_screensaver/tv_screensaver.py),
    with every Plasma session."""
    copy_project_file(
        "config/service/tv_screensaver/tv_screensaver.py",
        build_path("/usr/local/bin/x86-64-setup-tv-screensaver"),
        mode=0o755,
    )
    unit = "x86-64-setup-tv-screensaver.service"
    copy_project_file(f"config/service/tv_screensaver/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "plasma-workspace.target", unit)


def setup_retroarch_settings() -> None:
    """The per-platform RetroArch settings chosen in the repository (config/app/RetroArch/shared/),
    written into the shared folder as the user once Proton Drive is ready: the hub's only."""
    copy_project_file(
        "config/app/RetroArch/shared_settings.py",
        build_path("/usr/local/bin/x86-64-setup-retroarch-settings"),
        mode=0o755,
    )
    shared = PROJECT_ROOT / "config/app/RetroArch/shared"
    for file in sorted(path for path in shared.rglob("*") if path.is_file()):
        relative = file.relative_to(PROJECT_ROOT).as_posix()
        copy_project_file(relative, build_path(f"/usr/local/share/x86-64-setup/retroarch/shared/{file.relative_to(shared).as_posix()}"))
    unit = "x86-64-setup-retroarch-settings.service"
    copy_project_file(f"config/app/RetroArch/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), _PROTON_DRIVE_READY, unit)


def setup_backup(username: str) -> None:
    """Back up /persist to Proton Drive every night, a week kept (doc/RECIPES.md,
    "Back up and restore /persist").

    Root packs the archive (x86-64-setup-backup-pack.timer, the only schedule); the
    session sends it with the Proton Drive client and deletes what a week no longer
    needs (x86-64-setup-backup-upload.service: started by the pack, and once
    Proton Drive is ready).
    """
    copy_project_file(
        "config/setup/backup/x86-64-setup-backup-pack",
        build_path("/usr/local/bin/x86-64-setup-backup-pack"),
        mode=0o755,
    )
    copy_project_file(
        "config/setup/backup/backup_upload.py",
        build_path("/usr/local/bin/x86-64-setup-backup-upload"),
        mode=0o755,
    )
    copy_project_file(
        "config/setup/backup/backup_restore.py",
        build_path("/usr/local/bin/x86-64-setup-backup-restore"),
        mode=0o755,
    )
    copy_project_file(
        "config/setup/backup/exclude", build_path("/usr/local/share/x86-64-setup/backup-exclude")
    )
    write_file(build_path("/etc/x86-64-setup/backup-user"), f"{username}\n")
    for unit in ("x86-64-setup-backup-pack.service", "x86-64-setup-backup-pack.timer"):
        copy_project_file(f"config/setup/backup/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot("systemctl enable x86-64-setup-backup-pack.timer")
    unit = "x86-64-setup-backup-upload.service"
    copy_project_file(f"config/setup/backup/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), _PROTON_DRIVE_READY, unit)


CLIPBOARD_PUSH_KEY = PROJECT_ROOT / "private/secrets/clipboard_push_key"
CLIPBOARD_SYNC_TLS = PROJECT_ROOT / "private/secrets/clipboard_sync_tls"
CLIPBOARD_SYNC_CA = PROJECT_ROOT / "private/secrets/clipboard_sync_ca"


def setup_clipboard_sync(username: str) -> None:
    """Clipboard Sync's hub: one clipboard (text, images, files) for the desktop and
    the Pixel's profiles, whose app is in AArch64_setup/Clipboard Sync.
    """
    copy_project_file(
        "config/app/Clipboard Sync/clipboard_sync_hub.py",
        build_path("/usr/local/bin/x86-64-setup-clipboard-sync"),
        mode=0o755,
    )
    unit = "x86-64-setup-clipboard-sync.service"
    copy_project_file(f"config/app/Clipboard Sync/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)
    # Whose certificates the hub accepts: ~/app/Clipboard Sync/devices, kept by
    # clipboard_sync_device_cert.sh (deleting a line revokes the device).
    # The key shared with the app (git-ignored, synced by Proton Drive). The
    # hub runs as the user, hence the group.
    if CLIPBOARD_PUSH_KEY.is_file():
        write_file(
            build_path("/etc/x86-64-setup/clipboard_push.key"),
            CLIPBOARD_PUSH_KEY.read_text(),
            mode=0o640,
        )
        chroot(f"chown root:{username} /etc/x86-64-setup/clipboard_push.key")
    else:
        logger.warning("%s missing: Clipboard Sync's devices will be refused", CLIPBOARD_PUSH_KEY)
    # Its HTTPS certificate, which the app pins (its SHA-256 is the app's
    # "pin"): `openssl req -x509 -newkey rsa:3072 -days 36500 -nodes
    # -subj /CN=clipboard_sync -keyout private/secrets/clipboard_sync_tls.key
    # -out private/secrets/clipboard_sync_tls.crt`.
    # The authority of the devices' certificates (config/app/Clipboard Sync/
    # clipboard_sync_device_cert.sh); its key stays in private/secrets/:
    # `openssl req -x509 -newkey rsa:3072 -days 36500 -nodes
    # -subj "/CN=Clip Send devices" -addext basicConstraints=critical,CA:TRUE
    # -keyout private/secrets/clipboard_sync_ca.key -out private/secrets/clipboard_sync_ca.crt`.
    # RSA-3072, not P-256 (likely weakened: 256-bit curves, the NSA's
    # post-quantum advisory of December 2026); Android's TLS takes no ML-DSA
    # certificate yet.
    authority = CLIPBOARD_SYNC_CA.with_suffix(".crt")
    if authority.is_file():
        write_file(build_path("/etc/x86-64-setup/clipboard_sync_ca.crt"), authority.read_text(), mode=0o644)
    else:
        logger.warning("%s missing: Clipboard Sync's hub won't start", authority)
    certificate, key = CLIPBOARD_SYNC_TLS.with_suffix(".crt"), CLIPBOARD_SYNC_TLS.with_suffix(".key")
    if certificate.is_file() and key.is_file():
        write_file(build_path("/etc/x86-64-setup/clipboard_sync_tls.crt"), certificate.read_text(), mode=0o644)
        write_file(build_path("/etc/x86-64-setup/clipboard_sync_tls.key"), key.read_text(), mode=0o640)
        chroot(f"chown root:{username} /etc/x86-64-setup/clipboard_sync_tls.key")
    else:
        logger.warning("%s.crt/.key missing: Clipboard Sync's hub won't start", CLIPBOARD_SYNC_TLS)


def setup_pi_remote() -> None:
    """Pi Remote's hub (config/app/Pi/remote.py, installed with Pi's files): Pi
    sessions on the desktop, started and used from the phone's Pi Remote app
    (AArch64_setup). It uses Clipboard Sync's certificates, so it needs
    setup_clipboard_sync()'s files.
    """
    unit = "x86-64-setup-pi-remote.service"
    copy_project_file("config/app/Pi/remote.service", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


def setup_adb_tunnel() -> None:
    """adb Tunnel's relay (config/app/adb Tunnel/): the Pixel's adb on the
    desktop's localhost:15555, reached through the phone's adb Tunnel app
    (AArch64_setup), whatever profile is in front. It uses Clipboard Sync's
    certificates, so it needs setup_clipboard_sync()'s files; whose it accepts:
    ~/app/adb Tunnel/devices.
    """
    copy_project_file(
        "config/app/adb Tunnel/adb_tunnel.py",
        build_path("/usr/local/bin/x86-64-setup-adb-tunnel"),
        mode=0o755,
    )
    unit = "x86-64-setup-adb-tunnel.service"
    copy_project_file(f"config/app/adb Tunnel/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)


CLIPBOARD_SYNC_DEVICES = PROJECT_ROOT / "private/secrets/clipboard_sync_devices"


def setup_clipboard_sync_client(username: str, hostname: HostName) -> None:
    """Clipboard Sync on the other computers: their clipboard joins the desktop's
    hub (text, images, files), as the phones' do. Their certificate, named
    after the host, comes from
    `"config/app/Clipboard Sync/clipboard_sync_device_cert.sh" <host> private/secrets/clipboard_sync_devices`.
    """
    copy_project_file(
        "config/app/Clipboard Sync/clipboard_sync_hub.py",
        build_path("/usr/local/bin/x86-64-setup-clipboard-sync"),
        mode=0o755,
    )
    unit = "x86-64-setup-clipboard-sync-client.service"
    copy_project_file(f"config/app/Clipboard Sync/{unit}", build_path(f"/etc/systemd/user/{unit}"))
    enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", unit)
    files = {
        "clipboard_push.key": (CLIPBOARD_PUSH_KEY, 0o640),
        "clipboard_sync_tls.crt": (CLIPBOARD_SYNC_TLS.with_suffix(".crt"), 0o644),
        "clipboard_sync_device.crt": (CLIPBOARD_SYNC_DEVICES / f"{hostname}.crt", 0o644),
        "clipboard_sync_device.key": (CLIPBOARD_SYNC_DEVICES / f"{hostname}.key", 0o640),
    }
    if not all(source.is_file() for source, _ in files.values()):
        logger.warning("Clipboard Sync's secrets for %s missing: no shared clipboard", hostname)
        return
    for name, (source, mode) in files.items():
        write_file(build_path(f"/etc/x86-64-setup/{name}"), source.read_text(), mode=mode)
        if mode == 0o640:
            chroot(f"chown root:{username} /etc/x86-64-setup/{name}")


def setup_media_ranking_export() -> None:
    """Publish Brave's ranking bookmarks to the media_ranking repository (desktop only).

    Brave sync gives every machine the same bookmarks: one publisher is enough.
    """
    copy_project_file(
        "config/service/media_ranking/media_ranking_export.py",
        build_path("/usr/local/bin/x86-64-setup-media-ranking"),
        mode=0o755,
    )
    for unit in ("x86-64-setup-media-ranking.service", "x86-64-setup-media-ranking.path"):
        copy_project_file(
            f"config/service/media_ranking/{unit}", build_path(f"/etc/systemd/user/{unit}")
        )
        enable_unit(build_path("/etc/systemd/user"), _PROTON_DRIVE_READY, unit)


JELLYFIN_PATH = PROJECT_ROOT / "private/secrets/jellyfin_path"
# URL-safe, long enough not to be guessed (and safe inside the Caddyfile)
_JELLYFIN_PATH_FORMAT = re.compile(r"[A-Za-z0-9_-]{32,}")


def setup_jellyfin_proxy() -> None:
    """Jellyfin from the internet, for the devices on Proton VPN (desktop only).

    Caddy (config/app/Jellyfin/jellyfin_proxy.Caddyfile) answers on port 8920 with
    Headscale's certificate, and passes on only what is under the secret path
    (private/secrets/jellyfin_path, git-ignored, synced by Proton Drive; Jellyfin's Base
    URL is the same path), never the administration API. Without the secret
    the unit is installed but never starts (its ConditionPathExists=), so the
    certificate job can always restart it.
    """
    unit = "x86-64-setup-jellyfin-proxy.service"
    copy_project_file(
        "config/app/Jellyfin/jellyfin_proxy.Caddyfile",
        build_path("/etc/x86-64-setup/jellyfin_proxy.Caddyfile"),
    )
    copy_project_file(f"config/app/Jellyfin/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    enable_unit(build_path("/etc/systemd/system"), "multi-user.target", unit)
    if not JELLYFIN_PATH.is_file():
        logger.warning("%s missing: Jellyfin is not reachable from the internet", JELLYFIN_PATH)
        return
    secret = JELLYFIN_PATH.read_text().strip()
    if not _JELLYFIN_PATH_FORMAT.fullmatch(secret):
        logger.warning(
            "%s is not 32 or more of A-Z a-z 0-9 _ -: Jellyfin is not reachable from the internet",
            JELLYFIN_PATH,
        )
        return
    write_file(
        build_path("/etc/x86-64-setup/jellyfin_proxy.env"),
        f"JELLYFIN_PATH={secret}\n",
        mode=0o600,
    )


PORKBUN_KEY = PROJECT_ROOT / "private/secrets/porkbun_api.json"


def setup_headscale() -> None:
    """This tailnet's own coordination server, reached from the internet (desktop only).

    The packages (headscale, lego, miniupnpc) are in config/host/desktop/desktop.toml;
    config/app/Headscale/config.yaml says how it is reached. Its state (keys,
    devices) is persisted as /var/lib/private/headscale, its certificate as
    /var/lib/x86-64-setup-headscale-cert.
    """
    copy_project_file(
        "config/app/Headscale/config.yaml", build_path("/etc/headscale/config.yaml")
    )
    copy_project_file(
        "config/app/Headscale/acl.hujson", build_path("/etc/headscale/acl.hujson")
    )
    for script, name in (
        ("headscale_ddns.py", "x86-64-setup-headscale-ddns"),
        ("headscale_cert.sh", "x86-64-setup-headscale-cert"),
    ):
        copy_project_file(
            f"config/app/Headscale/{script}", build_path(f"/usr/local/bin/{name}"), mode=0o755
        )
    # Exit node for the Pixel's Headscale profile (20): forwarding on. The
    # advertisement itself (tailscale set --advertise-exit-node) and its
    # approval (headscale nodes approve-routes -i <desktop> -r 0.0.0.0/0,::/0)
    # live in the persisted Tailscale and Headscale state.
    copy_project_file(
        "config/app/Headscale/90-tailscale-exit-node.conf",
        build_path("/etc/sysctl.d/90-tailscale-exit-node.conf"),
    )
    copy_project_file(
        "config/host/desktop/NetworkManager/dispatcher.d/90-headscale-return-route",
        build_path("/etc/NetworkManager/dispatcher.d/90-headscale-return-route"),
        mode=0o755,
    )
    units = {
        "x86-64-setup-headscale.service": "multi-user.target",
        "x86-64-setup-headscale-ddns.service": None,
        "x86-64-setup-headscale-ddns.timer": "timers.target",
        "x86-64-setup-headscale-cert.service": None,
        "x86-64-setup-headscale-cert.timer": "timers.target",
    }
    for unit, target in units.items():
        copy_project_file(
            f"config/app/Headscale/{unit}", build_path(f"/etc/systemd/system/{unit}")
        )
        if target:
            enable_unit(build_path("/etc/systemd/system"), target, unit)
    # The unit's DynamicUser= keeps the state in /var/lib/private/headscale and
    # needs /var/lib/headscale left to systemd (its link to it). The package's
    # tmpfiles entry makes it a real folder, at install (pacman's hook) and at
    # every boot, and the service then never starts ("Failed to set up special
    # execution directory in /var/lib: File exists"): masked, and the folder
    # the install made goes (rmdir: it is empty, the state is elsewhere).
    tmpfiles = build_path("/etc/tmpfiles.d/headscale.conf")
    tmpfiles.parent.mkdir(parents=True, exist_ok=True)
    remove_path(tmpfiles)
    tmpfiles.symlink_to("/dev/null")
    made = build_path("/var/lib/headscale")
    if made.is_dir() and not made.is_symlink():
        made.rmdir()
    # Porkbun's API key, for the DNS record and the certificate (git-ignored,
    # synced by Proton Drive).
    if PORKBUN_KEY.is_file():
        write_file(
            build_path("/etc/x86-64-setup/porkbun_api.json"),
            PORKBUN_KEY.read_text(),
            mode=0o600,
        )
    else:
        logger.warning("%s missing: Headscale's DNS and certificate will not work", PORKBUN_KEY)

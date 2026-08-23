import base64
import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from util.shell import chroot, chroot_user, write_file, build_path, user_home, HostName

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def n_setup_apps(
    username: str,
    hostname: HostName,
    volume_storage: list["VolumeStorageConfig"],
    storage_letter: str | None,
) -> None:
    """Setup application wrappers and application-specific configurations."""
    _make_app_scripts_executable()
    _install_claude_wrapper()
    _install_codex_wrapper()
    _install_code_wrapper()
    _install_protonvpn_wrapper()
    _install_nextcloud_wrapper()
    _install_brave_wrapper()
    _install_brave_policies()
    _create_app_directories(username)
    _install_native_cli_tools(username)
    _remove_obsolete_emulator_desktop_files(username)
    _setup_sandboxed_qt_dark_theme(username)
    _setup_steam_library_dirs(username, volume_storage, storage_letter)
    _setup_qbittorrent(username, volume_storage, storage_letter)
    _remove_sandboxed_apps_dot_desktop_files()

    if hostname == "desktop":
        _setup_jellyfin(username)



def _make_app_scripts_executable() -> None:
    """Ensure app/*.sh scripts are executable (cloud sync strips permissions)."""
    project_root = Path(__file__).parent.parent
    app_dir = project_root / "app"
    for sh_file in app_dir.rglob("*.sh"):
        sh_file.chmod(0o755)


def _install_claude_wrapper() -> None:
    """Install the app-local Claude Code wrapper to /usr/local/bin/claude."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/claude.sh"
    write_file(build_path("/usr/local/bin/claude"), wrapper_src.read_text(), mode=0o755)


def _install_codex_wrapper() -> None:
    """Install the app-local Codex CLI wrapper to /usr/local/bin/codex."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/codex.sh"
    write_file(build_path("/usr/local/bin/codex"), wrapper_src.read_text(), mode=0o755)


def _install_code_wrapper() -> None:
    """Install VSCodium wrapper to /usr/local/bin/ so 'code .' opens VSCodium."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/VSCodium.sh"
    write_file(build_path("/usr/local/bin/code"), wrapper_src.read_text(), mode=0o755)


def _install_protonvpn_wrapper() -> None:
    """Install ProtonVPN wrapper to /usr/local/bin/protonvpn."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/ProtonVPN.sh"
    write_file(build_path("/usr/local/bin/protonvpn"), wrapper_src.read_text(), mode=0o755)


def _install_nextcloud_wrapper() -> None:
    """Install Nextcloud wrapper to /usr/local/bin/nextcloud."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/Nextcloud.sh"
    write_file(build_path("/usr/local/bin/nextcloud"), wrapper_src.read_text(), mode=0o755)


def _install_brave_wrapper() -> None:
    """Install Brave wrapper to /usr/local/bin/brave."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/Brave.sh"
    write_file(build_path("/usr/local/bin/brave"), wrapper_src.read_text(), mode=0o755)


def _install_brave_policies() -> None:
    """Install the managed Brave policies used by the sandboxed browser."""
    project_root = Path(__file__).parent.parent
    policy_src = project_root / "config/brave_policies.json"
    policies = json.loads(policy_src.read_text())
    policy_content = json.dumps(policies, indent=2) + "\n"
    policy_path = build_path("/etc/brave/policies/managed/20-personal-defaults.json")
    write_file(policy_path, policy_content)


def _create_app_directories(username: str) -> None:
    """Create app directories that sandboxed applications expect."""
    home = user_home(username)

    # Create directories for sandboxed applications
    for app in ["Nextcloud", "ProtonVPN", "Steam"]:
        app_home = home / f"local/app/{app}"
        app_home.mkdir(parents=True, exist_ok=True)

    # Keep cloud clients in the shared persistent cloud directory instead of
    # their default top-level folders in the user's home directory.
    for cloud_app in ["dropbox", "nextcloud", "proton_drive"]:
        (home / f"cloud/{cloud_app}").mkdir(parents=True, exist_ok=True)


def _install_native_cli_tools(username: str) -> None:
    """Install native Claude Code and Codex CLI builds into persistent app homes."""
    claude_home = f"/home/{username}/local/app/claude"
    codex_home = f"/home/{username}/local/app/codex"

    chroot_user(f"mkdir -p {claude_home} {codex_home}", username)
    chroot_user(
        f"curl -fsSL https://claude.ai/install.sh | env HOME={claude_home} bash",
        username,
    )
    chroot_user(
        "curl -fsSL https://chatgpt.com/codex/install.sh | "
        f"env CODEX_HOME={codex_home} CODEX_INSTALL_DIR={codex_home}/bin "
        "CODEX_NON_INTERACTIVE=1 sh",
        username,
    )


def _remove_obsolete_emulator_desktop_files(username: str) -> None:
    """Remove custom desktop entries for emulators replaced by RetroArch."""
    apps_dir = user_home(username) / ".local/share/applications"
    for name in ["Dolphin.desktop", "DuckStation.desktop", "PCSX2.desktop", "mGBA.desktop"]:
        path = apps_dir / name
        if path.exists():
            path.unlink()


def _setup_sandboxed_qt_dark_theme(username: str) -> None:
    """Install BreezeDark kdeglobals into sandboxed Qt app homes."""
    home = user_home(username)
    color_scheme = build_path("/usr/share/color-schemes/BreezeDark.colors")
    kde_settings = """
[General]
ColorScheme=BreezeDark
WidgetStyle=Breeze

[KDE]
LookAndFeelPackage=org.kde.breezedark.desktop
"""
    content = color_scheme.read_text() + kde_settings

    for app in ["Nextcloud", "Steam"]:
        write_file(home / f"local/app/{app}/.config/kdeglobals", content)

    chroot(f"chown -R {username}:{username} /home/{username}/local/app")


def _setup_steam_library_dirs(
    username: str,
    volume_storage: list["VolumeStorageConfig"],
    storage_letter: str | None,
) -> None:
    """Create mount point dirs inside Steam's sandbox home for game libraries.

    bwrap needs these directories to exist so it can bind-mount the real
    storage drives into the sandboxed home.
    """
    home = user_home(username)
    letters = [s.label for s in volume_storage]
    if storage_letter and storage_letter not in letters:
        letters.insert(0, storage_letter)

    for letter in letters:
        (home / f"local/app/Steam/local/storage/{letter}/play/steam").mkdir(
            parents=True, exist_ok=True
        )


def _remove_sandboxed_apps_dot_desktop_files() -> None:
    """Remove .desktop files for apps that are launched via sandbox scripts."""
    desktop_files = [
        "codium.desktop",
        "codium-url-handler.desktop",
        "brave-browser.desktop",
        "io.mgba.mGBA.desktop",
        "org.duckstation.DuckStation.desktop",
        "dolphin-emu.desktop",
        "pcsx2.desktop",
        "retroarch.desktop",
        "Cemu.desktop",
        "ryujinx.desktop",
        "rpcs3.desktop",
        "shadps4-qtlauncher.desktop",
        "steam.desktop",
        "com.nextcloud.desktopclient.nextcloud.desktop",
        "proton.vpn.app.gtk.desktop",
    ]
    for name in desktop_files:
        path = build_path(f"/usr/share/applications/{name}")
        if path.exists():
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
ExecStart=/home/{username}/cloud/arch_setup/app/Jellyfin.sh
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


def _setup_qbittorrent(
    username: str,
    volume_storage: list["VolumeStorageConfig"],
    storage_letter: str | None,
) -> None:
    """Configure qBittorrent with per-drive categories and a torrent scanner.

    Dropping a .torrent into ~/cloud/torrent/{letter}/{path}/ downloads to
    ~/local/storage/{letter}/{path}/. A systemd timer scans for new .torrent
    files and adds them to qBittorrent via its Web API.
    """
    home = user_home(username)
    app_home = home / "local/app/qBittorrent"
    config_dir = app_home / ".config/qBittorrent"

    # Compute available partition letters for this host
    letters = [s.label for s in volume_storage]
    if storage_letter and storage_letter not in letters:
        letters.insert(0, storage_letter)

    categories = _generate_categories(username, letters)
    write_file(config_dir / "categories.json", json.dumps(categories, indent=2) + "\n")

    # No built-in watched folders — the torrent-scanner service handles this
    write_file(config_dir / "watched_folders.json", "{}\n")

    conf = _generate_qbittorrent_conf(username, letters)
    write_file(config_dir / "qBittorrent.conf", conf)

    _setup_qbittorrent_service(username, home)
    _setup_torrent_scanner(username, home)

    chroot(f"chown -R {username}:{username} /home/{username}/local/app/qBittorrent")


def _setup_qbittorrent_service(username: str, home: Path) -> None:
    """Install systemd user service for qBittorrent (runs in podman container)."""
    service = f"""[Unit]
Description=qBittorrent
After=network-online.target

[Service]
Type=simple
ExecStart=/home/{username}/cloud/arch_setup/app/qBittorrent.sh
ExecStop=podman stop qbittorrent
Restart=on-failure
RestartSec=5
TimeoutStartSec=infinity

[Install]
WantedBy=default.target
"""
    write_file(home / ".config/systemd/user/qbittorrent.service", service)

    wants_dir = home / ".config/systemd/user/default.target.wants"
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "qbittorrent.service"
    if not symlink_path.exists():
        symlink_path.symlink_to("../qbittorrent.service")


def _setup_torrent_scanner(username: str, home: Path) -> None:
    """Install the torrent scanner script and systemd user timer.

    The scanner runs every 60s, checks if qBittorrent is running, and adds
    new .torrent files found in ~/cloud/torrent/{letter}/... via the Web API.
    """
    # Install scanner script from repo to /usr/local/bin/
    project_root = Path(__file__).parent.parent
    scanner_src = project_root / "script/torrent_scanner.py"
    write_file(build_path("/usr/local/bin/torrent-scanner"), scanner_src.read_text(), mode=0o755)

    # Systemd user service
    service = """[Unit]
Description=Scan ~/cloud/torrent/ and add new torrents to qBittorrent

[Service]
Type=oneshot
ExecStart=/usr/local/bin/torrent-scanner
"""
    write_file(home / ".config/systemd/user/torrent-scanner.service", service)

    # Systemd user timer (runs every 5s after login)
    timer = """[Unit]
Description=Periodically scan for new torrents

[Timer]
OnStartupSec=5
OnUnitActiveSec=5

[Install]
WantedBy=default.target
"""
    write_file(home / ".config/systemd/user/torrent-scanner.timer", timer)

    # Enable timer via symlink (systemctl --user enable doesn't work in chroot)
    wants_dir = home / ".config/systemd/user/default.target.wants"
    wants_dir.mkdir(parents=True, exist_ok=True)
    timer_link = wants_dir / "torrent-scanner.timer"
    if not timer_link.exists():
        timer_link.symlink_to("../torrent-scanner.timer")

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd")


def _generate_webui_password_hash(password: str = "adminadmin") -> str:
    """Generate PBKDF2-SHA512 hash for qBittorrent Web UI password."""
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000)
    b64_key = base64.b64encode(key).decode()
    b64_salt = base64.b64encode(salt).decode()
    return f"@ByteArray(SHA512:100000:{b64_key}:{b64_salt})"


def _generate_categories(username: str, letters: list[str]) -> dict:
    """Generate categories.json mapping drive letters to storage paths."""
    return {
        letter: {"save_path": f"/home/{username}/local/storage/{letter}"}
        for letter in letters
    }


def _generate_qbittorrent_conf(username: str, letters: list[str]) -> str:
    """Generate qBittorrent.conf with functional settings.

    Enables the Web API on localhost for the torrent scanner. GUI state
    (@ByteArray, @Size) is omitted — qBittorrent generates it on first launch.
    """
    default_save = f"/home/{username}/local/storage/{letters[0]}"

    return f"""[Application]
FileLogger\\Age=1
FileLogger\\AgeType=1
FileLogger\\Backup=true
FileLogger\\DeleteOld=true
FileLogger\\Enabled=true
FileLogger\\MaxSizeBytes=66560
FileLogger\\Path=/home/{username}/.local/share/qBittorrent/logs
GUI\\Notifications\\TorrentAdded=false

[BitTorrent]
MergeTrackersEnabled=true
Session\\DefaultSavePath={default_save}
Session\\Preallocation=true
Session\\QueueingSystemEnabled=false
Session\\StartPaused=false
[Core]
AutoDeleteAddedTorrentFile=Never

[LegalNotice]
Accepted=true

[Meta]
MigrationVersion=8

[Preferences]
General\\Locale=en
Search\\SearchEnabled=true
WebUI\\Address=127.0.0.1
WebUI\\AuthSubnetWhitelistEnabled=true
WebUI\\AuthSubnetWhitelist=127.0.0.0/8
WebUI\\Enabled=true
WebUI\\Password_PBKDF2="{_generate_webui_password_hash()}"
WebUI\\Port=8080

[RSS]
AutoDownloader\\DownloadRepacks=true
AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{{4}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}})", "(\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{4}})"
"""

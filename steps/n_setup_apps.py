import base64
import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from utils.shell import chroot, write_file, build_path, user_home, HostName
from utils.hosts import get_host_config, DesktopConfig

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def n_setup_apps(
    username: str,
    hostname: HostName,
    volume_storage: list["VolumeStorageConfig"],
    storage_letter: str | None,
) -> None:
    """Setup application-specific configurations (shadps4, jellyfin, qbittorrent)."""
    host = get_host_config(hostname)

    _setup_shadps4(username)
    _setup_qbittorrent(username, volume_storage, storage_letter)

    if isinstance(host, DesktopConfig):
        _setup_jellyfin(username)


def _setup_shadps4(username: str) -> None:
    """Download and setup ShadPS4Plus AppImage."""
    home = user_home(username)
    zip_url = "https://github.com/AzaharPlus/shadPS4Plus/releases/download/SHAD_PS4_PLUS_0_12_0_A/ShadPs4Plus-0.12.0-A-linux.zip"
    zip_path = f"/home/{username}/downloads/ShadPs4Plus-0.12.0-A-linux.zip"

    chroot(f"mkdir -p /home/{username}/downloads")
    chroot(f"curl -L {zip_url} -o {zip_path}")
    chroot(f"unzip -o {zip_path} -d /usr/local/bin/")
    chroot(f"rm {zip_path}")

    chroot("chmod +x /usr/local/bin/shadps4plus.AppImage")

    desktop_content = """[Desktop Entry]
Type=Application
Name=ShadPS4
Exec=/usr/local/bin/shadps4plus.AppImage
Icon=application-x-executable
Categories=Game;Emulator;
"""

    desktop_path = home / ".local/share/applications/shadps4.desktop"
    write_file(desktop_path, desktop_content)
    chroot(f"chown -R {username}:{username} /home/{username}/.local")


def _setup_jellyfin(username: str) -> None:
    """Setup Jellyfin media server as a systemd user service."""
    home = user_home(username)

    # Create systemd user service for Jellyfin server
    service_content = f"""[Unit]
Description=Jellyfin Media Server
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/jellyfin --webdir /usr/share/jellyfin/web --datadir /home/{username}/.local/share/jellyfin --configdir /home/{username}/.config/jellyfin --cachedir /home/{username}/.cache/jellyfin
Restart=on-failure
RestartSec=5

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
    config_dir = home / ".config/qBittorrent"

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

    # Create ~/cloud/torrent/{letter}/ for ALL hosts' partitions (not just this host's).
    # ~/cloud is Nextcloud-synced, so building any host seeds the full directory structure.
    all_letters = ["d", "e", "g", "h", "i", "j", "k", "l", "m", "n", "o"]
    for letter in all_letters:
        (home / f"cloud/torrent/{letter}").mkdir(parents=True, exist_ok=True)
    (home / "cloud/torrent-export").mkdir(parents=True, exist_ok=True)

    _setup_torrent_scanner(username, home)

    chroot(f"chown -R {username}:{username} /home/{username}/.config/qBittorrent")


def _setup_torrent_scanner(username: str, home: Path) -> None:
    """Install the torrent scanner script and systemd user timer.

    The scanner runs every 60s, checks if qBittorrent is running, and adds
    new .torrent files found in ~/cloud/torrent/{letter}/... via the Web API.
    """
    # Install scanner script from repo to /usr/local/bin/
    project_root = Path(__file__).parent.parent
    scanner_src = project_root / "scripts/torrent_scanner.py"
    write_file(build_path("/usr/local/bin/torrent-scanner"), scanner_src.read_text(), mode=0o755)

    # Systemd user service (only runs when qBittorrent is open)
    service = """[Unit]
Description=Scan ~/cloud/torrent/ and add new torrents to qBittorrent

[Service]
Type=oneshot
ExecCondition=/usr/bin/pgrep -x qbittorrent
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
Session\\TorrentExportDirectory=/home/{username}/cloud/torrent-export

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

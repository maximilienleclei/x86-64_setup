from pathlib import Path
from typing import TYPE_CHECKING

from config.config import STORAGE_MOUNT_ROOT
from util.shell import chroot, chroot_user, write_file, build_path, user_home

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

def _create_app_directories(username: str) -> None:
    """Create app directories that sandboxed applications expect."""
    home = user_home(username)

    # Create persistent homes for sandboxed applications.
    for app in [
        "Brave",
        "Sunshine",
        "Cemu",
        "Dropbox",
        "FortiClientVPN",
        "KDEConnect",
        "Ludusavi",
        "Nextcloud",
        "ProtonPass",
        "ProtonVPN",
        "RPCS3",
        "RetroArch",
        "Ryujinx",
        "Signal",
        "ShadPS4",
        "Steam",
        "WeChat",
    ]:
        app_home = home / f"app/{app}"
        app_home.mkdir(parents=True, exist_ok=True)


def _setup_sunshine(username: str) -> None:
    """Move Sunshine's native config into its persistent application home."""
    home = user_home(username)
    app_home = home / "app/Sunshine"
    app_config = app_home / ".config/sunshine"
    legacy_config = home / ".config/sunshine"
    legacy_app_home = home / "app/Apollo"

    app_home.mkdir(parents=True, exist_ok=True)
    _migrate_legacy_app_home(legacy_app_home, app_home)

    app_config.parent.mkdir(parents=True, exist_ok=True)
    if legacy_config.exists() or legacy_config.is_symlink():
        if app_config.exists() or app_config.is_symlink():
            raise RuntimeError(
                "Cannot migrate Sunshine state: both "
                f"{legacy_config} and {app_config} exist"
            )
        if not legacy_config.is_dir():
            raise RuntimeError(
                f"Cannot migrate Sunshine state: {legacy_config} is not a directory"
            )
        legacy_config.rename(app_config)

    app_config.mkdir(parents=True, exist_ok=True)
    # Sunshine's udev rules grant virtual input devices to this group.
    chroot(f"usermod --append --groups input {username}")
    # ``app_home`` is a host-side build path (under /mnt/build), while
    # ``chroot`` resolves absolute paths from the target root.
    chroot(f"chown -R {username}:{username} /home/{username}/app/Sunshine")


def _migrate_legacy_app_home(legacy_app_home: Path, app_home: Path) -> None:
    """Move files from the old Apollo home into Sunshine's home."""
    if not (legacy_app_home.exists() or legacy_app_home.is_symlink()):
        return
    if legacy_app_home.is_symlink():
        raise RuntimeError(
            f"Cannot migrate Sunshine state: {legacy_app_home} is a symlink"
        )

    for entry in legacy_app_home.iterdir():
        destination = app_home / entry.name
        if destination.exists() or destination.is_symlink():
            raise RuntimeError(
                "Cannot migrate Sunshine state: both "
                f"{legacy_app_home} and {app_home} contain {entry.name}"
            )
        entry.rename(destination)
    legacy_app_home.rmdir()


def _setup_ludusavi(username: str) -> None:
    """Move Ludusavi's native config into its persistent application home."""
    home = user_home(username)
    app_config = home / "app/Ludusavi/.config/ludusavi"
    legacy_config = home / ".config/ludusavi"

    app_config.parent.mkdir(parents=True, exist_ok=True)
    if legacy_config.exists() or legacy_config.is_symlink():
        if app_config.exists() or app_config.is_symlink():
            raise RuntimeError(
                "Cannot migrate Ludusavi state: both "
                f"{legacy_config} and {app_config} exist"
            )
        if not legacy_config.is_dir():
            raise RuntimeError(
                f"Cannot migrate Ludusavi state: {legacy_config} is not a directory"
            )
        legacy_config.rename(app_config)

    app_config.mkdir(parents=True, exist_ok=True)


def _install_native_cli_tools(username: str) -> None:
    """Install native Claude Code and Codex CLI builds into persistent app homes."""
    claude_home = f"/home/{username}/app/claude"
    codex_home = f"/home/{username}/app/codex"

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
    _remove_codex_installer_path(username)


def _remove_codex_installer_path(username: str) -> None:
    """Keep the raw Codex binary behind the app wrapper in shell PATH.

    The native installer adds its CODEX_INSTALL_DIR to shell startup files.
    That would bypass /usr/local/bin/codex, which is responsible for setting
    CODEX_HOME to the app-local directory.
    """
    home = user_home(username)
    codex_path_line = f'export PATH="/home/{username}/app/codex/bin:$PATH"'
    start_marker = "# >>> Codex installer >>>"
    end_marker = "# <<< Codex installer <<<"

    for filename in [".bashrc", ".bash_profile", ".profile", ".zshrc"]:
        startup_file = home / filename
        if not startup_file.exists():
            continue

        cleaned: list[str] = []
        in_codex_block = False
        changed = False
        for line in startup_file.read_text().splitlines(keepends=True):
            stripped = line.rstrip("\r\n")
            if stripped == start_marker:
                in_codex_block = True
                changed = True
                continue
            if in_codex_block:
                if stripped == end_marker:
                    in_codex_block = False
                continue
            if stripped == codex_path_line:
                changed = True
                continue
            cleaned.append(line)

        if changed and not in_codex_block:
            startup_file.write_text("".join(cleaned))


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

    for app in ["KDEConnect", "Nextcloud", "Signal", "Steam", "WeChat"]:
        write_file(home / f"app/{app}/.config/kdeglobals", content)

    config_files = [
        f"/home/{username}/app/{app}/.config/kdeglobals"
        for app in ["KDEConnect", "Nextcloud", "Signal", "Steam", "WeChat"]
    ]
    chroot(f"chown {username}:{username} " + " ".join(config_files))


def _setup_steam_library_dirs(
    username: str,
    volume_storage: list["VolumeStorageConfig"],
    main_disk_name: str,
) -> None:
    """Create storage mount directories inside Steam's sandbox home."""
    home = user_home(username)
    storage_names = [storage.directory_name for storage in volume_storage]
    if main_disk_name not in storage_names:
        storage_names.insert(0, main_disk_name)

    for storage_name in storage_names:
        (home / f"app/Steam/{STORAGE_MOUNT_ROOT}/{storage_name}/play/steam").mkdir(
            parents=True, exist_ok=True
        )


def _setup_qbittorrent(
    username: str,
) -> None:
    """Configure the native qBittorrent GUI and its tray behavior."""
    home = user_home(username)
    app_home = home / "app/qBittorrent"
    config_dir = home / ".config/qBittorrent"

    # Keep downloads in the existing persistent application tree while using
    # qBittorrent's normal XDG locations for the native GUI profile.
    (app_home / "downloads").mkdir(parents=True, exist_ok=True)

    conf = _generate_qbittorrent_conf(username)
    write_file(config_dir / "qBittorrent.conf", conf)

    _remove_legacy_qbittorrent_setup(home)

    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/app/qBittorrent "
        f"/home/{username}/.config/qBittorrent"
    )


def _remove_legacy_qbittorrent_setup(home: Path) -> None:
    """Remove the old qBittorrent user service."""
    legacy_paths = (
        home / ".config/systemd/user/qbittorrent.service",
        home / ".config/systemd/user/default.target.wants/qbittorrent.service",
    )
    for path in legacy_paths:
        if path.exists() or path.is_symlink():
            path.unlink()


def _generate_qbittorrent_conf(username: str) -> str:
    """Generate qBittorrent.conf with functional settings.

    The native GUI starts hidden in the system tray. Downloads stay in
    qBittorrent's persistent application directory.
    """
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
Session\\DefaultSavePath=/home/{username}/app/qBittorrent/downloads
Session\\Preallocation=true
Session\\QueueingSystemEnabled=false
Session\\StartPaused=false

[GUI]
StartUpWindowState=Hidden

[Core]
AutoDeleteAddedTorrentFile=Never

[LegalNotice]
Accepted=true

[Meta]
MigrationVersion=8

[Preferences]
General\\CloseToTray=true
General\\Locale=en
General\\MinimizeToTray=true
General\\NoSplashScreen=true
General\\StartMinimized=true
General\\SystrayEnabled=true
Search\\SearchEnabled=true
WebUI\\Enabled=false

[RSS]
AutoDownloader\\DownloadRepacks=true
AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{{4}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}})", "(\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{4}})"
"""

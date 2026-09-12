import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from config.config import STORAGE_MOUNT_ROOT
from util.shell import chroot, chroot_user, write_file, build_path, user_home


_LUDUSAVI_BACKUP_RELATIVE_PATH = (
    "cloud/Dropbox/consume/play/digital/self/Ludusavi"
)

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

def _create_app_directories(username: str) -> None:
    """Create app directories that sandboxed applications expect."""
    home = user_home(username)

    # Create persistent homes for sandboxed applications.
    for app in [
        "Brave",
        "Apollo",
        "Cemu",
        "Dropbox",
        "FortiClientVPN",
        "KDEConnect",
        "Ludusavi",
        "Moonlight",
        "Nextcloud",
        "ProtonPass",
        "ProtonVPN",
        "RPCS3",
        "RetroArch",
        "Ryujinx",
        "Signal",
        "ShadPS4",
        "Nicotine+",
        "Steam",
        "WeChat",
    ]:
        app_home = home / f"app/{app}"
        app_home.mkdir(parents=True, exist_ok=True)


def _setup_apollo(username: str) -> None:
    """Move Apollo's native config into its persistent application home."""
    home = user_home(username)
    app_home = home / "app/Apollo"
    app_config = app_home / ".config/sunshine"
    legacy_config = home / ".config/sunshine"

    app_config.parent.mkdir(parents=True, exist_ok=True)
    if legacy_config.exists() or legacy_config.is_symlink():
        if app_config.exists() or app_config.is_symlink():
            raise RuntimeError(
                "Cannot migrate Apollo state: both "
                f"{legacy_config} and {app_config} exist"
            )
        if not legacy_config.is_dir():
            raise RuntimeError(
                f"Cannot migrate Apollo state: {legacy_config} is not a directory"
            )
        shutil.move(str(legacy_config), str(app_config))

    app_config.mkdir(parents=True, exist_ok=True)
    # Apollo's udev rules grant virtual input devices to this group.
    chroot(f"usermod --append --groups input {username}")
    # ``app_home`` is a host-side build path (under /mnt/build), while
    # ``chroot`` resolves absolute paths from the target root.
    chroot(f"chown -R {username}:{username} /home/{username}/app/Apollo")


def _setup_ludusavi(username: str) -> None:
    """Move Ludusavi's config into its app home and set its backup paths."""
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
        shutil.move(str(legacy_config), str(app_config))

    app_config.mkdir(parents=True, exist_ok=True)
    _set_ludusavi_backup_paths(
        app_config / "config.yaml",
        f"/home/{username}/{_LUDUSAVI_BACKUP_RELATIVE_PATH}",
    )


def _setup_nicotine(username: str, hostname: str) -> None:
    """Keep Nicotine+'s recoverable state in host-specific Dropbox storage."""
    home = user_home(username)
    app_home = home / "app/Nicotine+"
    config_dir = app_home / ".config/nicotine"
    data_dir = app_home / ".local/share/nicotine"
    dropbox_root = home / "cloud/Dropbox/consume/Nicotine+"
    dropbox_state = dropbox_root / hostname
    dropbox_config = dropbox_state / "config"
    dropbox_data = dropbox_state / "data"

    _migrate_app_state_path(
        home / ".config/nicotine",
        config_dir,
        "Nicotine+ configuration",
    )
    _migrate_app_state_path(
        home / ".local/share/nicotine",
        data_dir,
        "Nicotine+ data",
    )

    _ensure_nicotine_state_link(config_dir, dropbox_config)
    _ensure_nicotine_state_link(data_dir, dropbox_data)
    _ensure_nicotine_config(dropbox_config / "config")

    for relative_path in ("downloads", "incomplete", "received"):
        (app_home / relative_path).mkdir(parents=True, exist_ok=True)

    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/app/Nicotine+ "
        f"/home/{username}/cloud/Dropbox/consume/Nicotine+"
    )


def _ensure_nicotine_state_link(app_path: Path, dropbox_path: Path) -> None:
    """Move a Nicotine+ state directory to Dropbox and leave a relative link."""
    if app_path.is_symlink():
        if app_path.resolve(strict=False) != dropbox_path.resolve(strict=False):
            raise RuntimeError(
                f"Cannot migrate Nicotine+ state: {app_path} points elsewhere"
            )
    elif app_path.exists():
        if dropbox_path.exists() or dropbox_path.is_symlink():
            if not app_path.is_dir() or not dropbox_path.is_dir() or any(
                dropbox_path.iterdir()
            ):
                raise RuntimeError(
                    f"Cannot migrate Nicotine+ state: both {app_path} and "
                    f"{dropbox_path} exist"
                )
            for child in app_path.iterdir():
                shutil.move(str(child), str(dropbox_path / child.name))
            app_path.rmdir()
        else:
            dropbox_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(app_path), str(dropbox_path))

    dropbox_path.mkdir(parents=True, exist_ok=True)
    if not app_path.is_symlink():
        app_path.parent.mkdir(parents=True, exist_ok=True)
        relative_target = os.path.relpath(dropbox_path, app_path.parent)
        app_path.symlink_to(relative_target, target_is_directory=True)


def _ensure_nicotine_config(config_path: Path) -> None:
    """Give a new profile local content folders while retaining existing config."""
    if config_path.exists():
        return

    write_file(
        config_path,
        "[transfers]\n"
        "incompletedir=${NICOTINE_CONTENT_HOME}/incomplete\n"
        "downloaddir=${NICOTINE_CONTENT_HOME}/downloads\n"
        "uploaddir=${NICOTINE_CONTENT_HOME}/received\n",
    )


def _set_ludusavi_backup_paths(config_path: Path, backup_path: str) -> None:
    """Set Ludusavi's backup and restore paths without discarding its settings."""
    content = config_path.read_text() if config_path.exists() else "---\n"
    lines = content.splitlines(keepends=True)
    sections = {"backup", "restore"}
    seen_sections: set[str] = set()
    seen_paths: set[str] = set()
    current_section: str | None = None
    rewritten: list[str] = []

    def add_missing_path(section: str) -> None:
        if section in sections and section in seen_sections and section not in seen_paths:
            rewritten.append(f"  path: {backup_path}\n")
            seen_paths.add(section)

    for line in lines:
        stripped = line.strip()
        if stripped and not line[0].isspace() and stripped.endswith(":"):
            add_missing_path(current_section or "")
            current_section = stripped[:-1]
            if current_section in sections:
                seen_sections.add(current_section)

        if current_section in sections and line.startswith("  path:"):
            ending = "\n" if line.endswith("\n") else ""
            rewritten.append(f"  path: {backup_path}{ending}")
            seen_paths.add(current_section)
        else:
            rewritten.append(line)

    add_missing_path(current_section or "")
    if rewritten and not rewritten[-1].endswith("\n"):
        rewritten.append("\n")
    for section in ("backup", "restore"):
        if section not in seen_sections:
            rewritten.extend(
                (
                    f"{section}:\n",
                    f"  path: {backup_path}\n",
                )
            )

    write_file(config_path, "".join(rewritten))


def _migrate_app_state_path(
    legacy_path: Path,
    app_path: Path,
    description: str,
) -> None:
    """Move one legacy app state path, refusing to overwrite app-local state."""
    if not legacy_path.exists() and not legacy_path.is_symlink():
        return

    if app_path.exists() or app_path.is_symlink():
        if legacy_path.is_dir() and app_path.is_dir() and not any(app_path.iterdir()):
            app_path.rmdir()
        else:
            raise RuntimeError(
                f"Cannot migrate {description}: both "
                f"{legacy_path} and {app_path} exist"
            )

    app_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(legacy_path), str(app_path))


def _setup_kdeconnect(username: str) -> None:
    """Move KDE Connect daemon state into its persistent application home."""
    home = user_home(username)
    app_home = home / "app/KDEConnect"

    _migrate_app_state_path(
        home / ".config/kdeconnect",
        app_home / ".config/kdeconnect",
        "KDE Connect configuration",
    )
    _migrate_app_state_path(
        home / ".config/kdeconnectrc",
        app_home / ".config/kdeconnectrc",
        "KDE Connect settings",
    )
    _migrate_app_state_path(
        home / ".local/share/kdeconnect",
        app_home / ".local/share/kdeconnect",
        "KDE Connect data",
    )

    (app_home / ".config/kdeconnect").mkdir(parents=True, exist_ok=True)
    (app_home / ".local/share/kdeconnect").mkdir(parents=True, exist_ok=True)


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

    for app in [
        "KDEConnect",
        "Nextcloud",
        "qBittorrent",
        "Signal",
        "Steam",
        "WeChat",
    ]:
        write_file(home / f"app/{app}/.config/kdeglobals", content)

    config_files = [
        f"/home/{username}/app/{app}/.config/kdeglobals"
        for app in [
            "KDEConnect",
            "Nextcloud",
            "qBittorrent",
            "Signal",
            "Steam",
            "WeChat",
        ]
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
    hostname: str,
) -> None:
    """Configure the native qBittorrent GUI and its tray behavior."""
    home = user_home(username)
    app_home = home / "app/qBittorrent"
    config_dir = app_home / ".config/qBittorrent"
    data_dir = app_home / ".local/share/qBittorrent"
    dropbox_state = home / "cloud/Dropbox/consume/qBittorrent"
    dropbox_machine_state = dropbox_state / hostname

    _migrate_app_state_path(
        home / ".config/qBittorrent",
        config_dir,
        "qBittorrent configuration",
    )
    _migrate_app_state_path(
        home / ".local/share/qBittorrent",
        data_dir,
        "qBittorrent data",
    )

    _ensure_local_qbittorrent_config(config_dir, dropbox_state)
    _link_qbittorrent_state(data_dir, dropbox_machine_state)

    # Keep both downloads and the native qBittorrent GUI profile in the
    # persistent application tree.
    (app_home / "downloads").mkdir(parents=True, exist_ok=True)

    conf = _generate_qbittorrent_conf(username)
    write_file(config_dir / "qBittorrent.conf", conf)

    _remove_legacy_qbittorrent_setup(home)

    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/app/qBittorrent "
        f"/home/{username}/cloud/Dropbox/consume/qBittorrent"
    )


def _link_qbittorrent_state(
    data_dir: Path,
    dropbox_machine_state: Path,
) -> None:
    """Keep this host's recoverable qBittorrent state in Dropbox."""
    dropbox_machine_state.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    _ensure_qbittorrent_state_link(
        data_dir / "BT_backup",
        dropbox_machine_state,
        True,
    )


def _ensure_local_qbittorrent_config(
    config_dir: Path,
    dropbox_state: Path,
) -> None:
    """Keep qBittorrent's optional configuration local to this machine."""
    old_dropbox_config = dropbox_state / "config"

    if config_dir.is_symlink():
        if config_dir.resolve(strict=False) != old_dropbox_config.resolve(
            strict=False
        ):
            raise RuntimeError(
                f"Cannot migrate qBittorrent configuration: {config_dir} "
                "points elsewhere"
            )
        config_dir.unlink()
        if old_dropbox_config.exists() or old_dropbox_config.is_symlink():
            shutil.move(str(old_dropbox_config), str(config_dir))
    elif config_dir.exists() and not config_dir.is_dir():
        raise RuntimeError(
            f"Cannot use qBittorrent configuration directory: {config_dir} "
            "is not a directory"
        )

    config_dir.mkdir(parents=True, exist_ok=True)


def _ensure_qbittorrent_state_link(
    app_path: Path,
    dropbox_path: Path,
    is_dir: bool,
) -> None:
    """Move one state item to Dropbox and leave an app-local relative link."""
    if app_path.is_symlink():
        if app_path.resolve(strict=False) != dropbox_path.resolve(strict=False):
            raise RuntimeError(
                f"Cannot migrate qBittorrent state: {app_path} points elsewhere"
            )
    elif app_path.exists():
        if dropbox_path.exists() or dropbox_path.is_symlink():
            if not is_dir or not dropbox_path.is_dir() or any(dropbox_path.iterdir()):
                raise RuntimeError(
                    f"Cannot migrate qBittorrent state: both {app_path} and "
                    f"{dropbox_path} exist"
                )
            for child in app_path.iterdir():
                shutil.move(str(child), str(dropbox_path / child.name))
            app_path.rmdir()
        else:
            dropbox_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(app_path), str(dropbox_path))

    if is_dir:
        dropbox_path.mkdir(parents=True, exist_ok=True)
    else:
        dropbox_path.parent.mkdir(parents=True, exist_ok=True)

    if not app_path.is_symlink():
        app_path.parent.mkdir(parents=True, exist_ok=True)
        relative_target = os.path.relpath(dropbox_path, app_path.parent)
        app_path.symlink_to(relative_target, target_is_directory=is_dir)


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

    The disk I/O settings keep memory bounded for large torrent collections.
    With libtorrent 2.x, the legacy disk-cache setting is not the effective
    memory control; the pread/pwrite backend avoids retaining large private
    mmap-backed regions while preserving the kernel's reclaimable OS cache.

    Queueing keeps the HDD work set bounded while leaving active seeds and the
    total active-torrent count unrestricted. Existing manually paused torrents
    remain under the user's control.

    The outbound request queue is bounded as well; its limit is per peer, so a
    finite value prevents a large peer set from retaining an unbounded amount
    of pending disk-read data.
    """
    return f"""[Application]
FileLogger\\Age=1
FileLogger\\AgeType=1
FileLogger\\Backup=true
FileLogger\\DeleteOld=true
FileLogger\\Enabled=true
FileLogger\\MaxSizeBytes=66560
FileLogger\\Path=/home/{username}/app/qBittorrent/.local/share/qBittorrent/logs
GUI\\Notifications\\TorrentAdded=false

[BitTorrent]
MergeTrackersEnabled=true
Session\\DefaultSavePath=/home/{username}/app/qBittorrent/downloads
Session\\CheckingMemUsageSize=16
Session\\MaxActiveCheckingTorrents=1
Session\\DiskIOType=4
Session\\DiskIOReadMode=1
Session\\DiskIOWriteMode=1
Session\\DiskQueueSize=268435456
Session\\FilePoolSize=256
Session\\MaxOutstandingBlockRequests=200
Session\\MaxActiveDownloads=8
Session\\MaxActiveUploads=-1
Session\\MaxActiveTorrents=-1
Session\\Preallocation=true
Session\\QueueingSystemEnabled=true
Session\\RequestQueueSize=100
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

[Toolbar]
textPosition=0

[RSS]
AutoDownloader\\DownloadRepacks=true
AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{{4}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}})", "(\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{4}})"
"""

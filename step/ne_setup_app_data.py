import os
from pathlib import Path
from typing import TYPE_CHECKING

from config.apps import app_home_names, qt_dark_theme_app_names
from config.config import STORAGE_MOUNT_ROOT
from util.shell import (
    build_path, chroot, chroot_user, copy_project_file, user_home, write_file,
)


_LUDUSAVI_BACKUP_RELATIVE_PATH = (
    "cloud/Proton Drive/consume/play/digital/self/Ludusavi"
)
_RETROARCH_DATA_RELATIVE_PATH = (
    "cloud/Proton Drive/consume/play/digital/self/RetroArch"
)

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig


def create_app_directories(username: str) -> None:
    """Create the persistent homes of the apps registered in config/apps.py."""
    home = user_home(username)

    for app in app_home_names():
        app_home = home / f"app/{app}"
        app_home.mkdir(parents=True, exist_ok=True)
        # Made by root here: the setup scripts run as the user write into it.
        chroot(f"chown {username}:{username} /home/{username}/app/{app}")


_RETROARCH_SHARED_DIRS = ("saves", "states")


def _in_dropbox(path: Path) -> Path:
    """Where ``path`` was before Proton Drive replaced Dropbox."""
    return Path(str(path).replace("/cloud/Proton Drive/", "/cloud/Dropbox/", 1))


def _link_into_proton_drive(local: Path, target: Path, legacy_target: Path) -> None:
    """Make ``local`` a link to ``target``, a folder in Proton Drive.

    Proton Drive is not mounted during the build, so nothing may be created
    there: files below its mount point would keep it from being mounted.
    Local state that is not a link yet is kept next to it.
    """
    if local.is_symlink():
        link = Path(os.path.normpath(local.parent / local.readlink()))
        # An older build's relative link resolves to a path in the build root.
        if link == target or link == build_path(str(target)):
            return
        if link not in (legacy_target, build_path(str(legacy_target))):
            raise RuntimeError(f"Cannot use {local}: it points to {link}")
        local.unlink()
    elif local.exists():
        if not local.is_dir():
            raise RuntimeError(f"Cannot use {local}: it is not a directory")
        if any(local.iterdir()):
            backup = local.with_name(f"{local.name}.local-backup")
            if backup.exists() or backup.is_symlink():
                raise RuntimeError(f"Migration backup already exists: {backup}")
            local.rename(backup)
        else:
            local.rmdir()
    local.parent.mkdir(parents=True, exist_ok=True)
    local.symlink_to(target, target_is_directory=True)


def setup_retroarch(username: str) -> None:
    """Keep RetroArch config local; link only saves and states into Proton Drive."""
    home = user_home(username)
    app_data = home / "app/RetroArch/.config/retroarch"

    if app_data.is_symlink() or (app_data.exists() and not app_data.is_dir()):
        raise RuntimeError(f"Cannot use RetroArch data path: {app_data}")
    app_data.mkdir(parents=True, exist_ok=True)

    for name in _RETROARCH_SHARED_DIRS:
        path = Path(f"/home/{username}") / _RETROARCH_DATA_RELATIVE_PATH / name
        _link_into_proton_drive(app_data / name, path, _in_dropbox(path))

    # ``app_data`` is a host-side build path, while ``chroot`` resolves
    # absolute paths from the target root.
    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/app/RetroArch/.config/retroarch"
    )


def install_vscodium_extensions(username: str) -> None:
    """Install CSV support into the persistent home used by the VSCodium wrapper."""
    app_home = f"/home/{username}/app/VSCodium"
    chroot_user(
        f"/usr/bin/codium --user-data-dir {app_home}/.config/VSCodium "
        f"--extensions-dir {app_home}/.vscode-oss/extensions "
        "--install-extension repreng.csv",
        username,
    )


def setup_apollo(username: str) -> None:
    """Prepare Apollo's config directory in its persistent application home."""
    home = user_home(username)
    app_home = home / "app/Apollo"
    app_config = app_home / ".config/sunshine"

    app_config.mkdir(parents=True, exist_ok=True)
    # Apollo's udev rules grant virtual input devices to this group.
    chroot(f"usermod --append --groups input {username}")
    # ``app_home`` is a host-side build path (under /mnt/build), while
    # ``chroot`` resolves absolute paths from the target root.
    chroot(f"chown -R {username}:{username} /home/{username}/app/Apollo")


def setup_ludusavi(username: str) -> None:
    """Set the backup paths in Ludusavi's config in its app home."""
    home = user_home(username)
    app_config = home / "app/Ludusavi/.config/ludusavi"

    app_config.mkdir(parents=True, exist_ok=True)
    _set_ludusavi_backup_paths(
        app_config / "config.yaml",
        f"/home/{username}/{_LUDUSAVI_BACKUP_RELATIVE_PATH}",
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


def setup_kdeconnect(username: str) -> None:
    """Create KDE Connect's state directories in its persistent application home."""
    home = user_home(username)
    app_home = home / "app/KDEConnect"

    (app_home / ".config/kdeconnect").mkdir(parents=True, exist_ok=True)
    (app_home / ".local/share/kdeconnect").mkdir(parents=True, exist_ok=True)


def install_native_cli_tools(username: str) -> None:
    """Install Claude Code, Codex and Pi with their upstream installers."""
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
    chroot_user("python3 /usr/local/lib/x86-64-setup-pi/pi.py --install-runtime", username)


_PROTON_SETUP = "/usr/local/lib/x86-64-setup-proton/setup.sh"


def setup_proton(username: str) -> None:
    """Fill ~/app/Proton (the Proton sandbox's home, app/Proton.sh) with the pinned
    Proton build and umu's runtime: config/proton/setup.sh."""
    copy_project_file("config/proton/setup.sh", build_path(_PROTON_SETUP), mode=0o755)
    chroot_user(_PROTON_SETUP, username)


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


def setup_sandboxed_qt_dark_theme(username: str) -> None:
    """Install BreezeDark kdeglobals into sandboxed Qt app homes.

    The apps are those with ``qt_dark_theme=True`` in config/apps.py.
    """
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

    apps = qt_dark_theme_app_names()
    for app in apps:
        write_file(home / f"app/{app}/.config/kdeglobals", content)

    config_files = [
        f"/home/{username}/app/{app}/.config/kdeglobals" for app in apps
    ]
    chroot(f"chown {username}:{username} " + " ".join(config_files))


def setup_steam_library_dirs(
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


def setup_qbittorrent(
    username: str,
    hostname: str,
) -> None:
    """Configure the native qBittorrent GUI and its tray behavior."""
    home = user_home(username)
    app_home = home / "app/qBittorrent"
    config_dir = app_home / ".config/qBittorrent"
    data_dir = app_home / ".local/share/qBittorrent"
    state = Path(f"/home/{username}/cloud/Proton Drive/consume/qBittorrent") / hostname

    if config_dir.is_symlink() or (config_dir.exists() and not config_dir.is_dir()):
        raise RuntimeError(f"Cannot use qBittorrent configuration directory: {config_dir}")
    config_dir.mkdir(parents=True, exist_ok=True)
    _link_into_proton_drive(data_dir / "BT_backup", state, _in_dropbox(state))

    # Keep both downloads and the native qBittorrent GUI profile in the
    # persistent application tree.
    (app_home / "downloads").mkdir(parents=True, exist_ok=True)

    conf = _generate_qbittorrent_conf(username)
    write_file(config_dir / "qBittorrent.conf", conf)

    chroot(
        f"chown -R {username}:{username} /home/{username}/app/qBittorrent"
    )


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
FileLogger\\Path=/home/{username}/app/qBittorrent/.local/share/qBittorrent/logs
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

[Toolbar]
textPosition=0

[RSS]
AutoDownloader\\DownloadRepacks=true
AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{{4}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}})", "(\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{4}})"
"""

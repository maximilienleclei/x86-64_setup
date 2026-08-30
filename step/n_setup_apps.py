import base64
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import URLError
from urllib.request import Request, urlopen

from config.config import STORAGE_MOUNT_ROOT
from util.brave_web_apps import (
    BRAVE_WEB_APP_DESKTOP_PREFIX,
    BRAVE_WEB_APP_ICON_DIR,
    BRAVE_WEB_APPS,
    BraveWebApp,
    desktop_entry,
    desktop_filename,
    favicon_url,
    icon_filename,
)
from util.shell import chroot, chroot_user, write_file, build_path, user_home, HostName

if TYPE_CHECKING:
    from config.config import VolumeStorageConfig

logger = logging.getLogger(__name__)

_SANDBOXED_APP_WRAPPERS = {
    "arch-setup-proton-pass": "app/ProtonPass.sh",
    "arch-setup-signal": "app/Signal.sh",
    "signal-desktop": "app/Signal.sh",
    "arch-setup-wechat": "app/WeChat.sh",
    "wechat": "app/WeChat.sh",
    "arch-setup-kdeconnect": "app/KDEConnect.sh",
    "kdeconnect-app": "app/KDEConnect.sh",
    "arch-setup-steam": "app/Steam.sh",
    "arch-setup-cemu": "app/emulator/Cemu.sh",
    "arch-setup-rpcs3": "app/emulator/RPCS3.sh",
    "arch-setup-retroarch": "app/emulator/RetroArch.sh",
    "arch-setup-ryujinx": "app/emulator/Ryujinx.sh",
    "arch-setup-shadps4": "app/emulator/ShadPS4.sh",
    "arch-setup-qbittorrent": "app/qBittorrent.sh",
    "arch-setup-jellyfin": "app/Jellyfin.sh",
}

_FORTICLIENT_HOSTS = {"desktop", "macbook", "legion"}
_DROPBOX_STATE_DIRS = (".dropbox", ".dropbox-dist")


def n_setup_apps(
    username: str,
    hostname: HostName,
    volume_storage: list["VolumeStorageConfig"],
    main_disk_name: str,
) -> None:
    """Setup application wrappers and application-specific configurations."""
    _make_app_scripts_executable()
    _install_claude_wrapper()
    _install_codex_wrapper()
    _install_code_wrapper()
    _install_protonvpn_wrapper()
    _install_nextcloud_wrapper()
    _install_sandboxed_app_wrappers()
    _setup_dropbox_autostart(username)
    _install_forticlient_wrapper(hostname)
    _disable_forticlient_autostart(hostname)
    _install_brave_wrapper()
    _install_brave_policies()
    _install_brave_web_apps(username, hostname)
    _create_app_directories(username)
    _setup_dropbox_state_paths(username)
    _install_brave_profile_preferences(username)
    _install_native_cli_tools(username)
    _remove_obsolete_emulator_desktop_files(username)
    _setup_sandboxed_qt_dark_theme(username)
    _setup_steam_library_dirs(username, volume_storage, main_disk_name)
    _setup_qbittorrent(username)
    _remove_sandboxed_apps_dot_desktop_files()

    if hostname == "desktop":
        _setup_jellyfin(username)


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
    """Start FortiClient's tray only when its GUI is explicitly launched."""
    wrapper_path = build_path("/usr/local/bin/arch-setup-forticlient")
    if hostname not in _FORTICLIENT_HOSTS:
        if wrapper_path.exists() or wrapper_path.is_symlink():
            wrapper_path.unlink()
        return

    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/FortiClient.sh"
    write_file(wrapper_path, wrapper_src.read_text(), mode=0o755)


def _make_app_scripts_executable() -> None:
    """Restore executable bits when the payload allows source-file changes.

    The live ISO payload is normally mounted read-only.  The installed wrapper
    files receive mode 0755 in ``write_file()``, so a read-only source payload
    must not abort the build here.
    """
    project_root = Path(__file__).parent.parent
    app_dir = project_root / "app"
    for sh_file in app_dir.rglob("*.sh"):
        if sh_file.stat().st_mode & 0o111 == 0o111:
            continue
        try:
            sh_file.chmod(0o755)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
                logger.warning(
                    "Could not set executable bit on read-only payload file %s; "
                    "installed copies set their own mode",
                    sh_file,
                )
                continue
            raise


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
    """Install Nextcloud wrappers to /usr/local/bin."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/Nextcloud.sh"
    write_file(build_path("/usr/local/bin/nextcloud"), wrapper_src.read_text(), mode=0o755)
    open_url_src = project_root / "app/NextcloudOpenURL.sh"
    write_file(
        build_path("/usr/local/bin/nextcloud-open-url"),
        open_url_src.read_text(),
        mode=0o755,
    )


def _install_sandboxed_app_wrappers() -> None:
    """Install wrappers whose launchers must not depend on the source checkout."""
    project_root = Path(__file__).parent.parent
    for command, relative_source in _SANDBOXED_APP_WRAPPERS.items():
        wrapper_src = project_root / relative_source
        write_file(
            build_path(f"/usr/local/bin/{command}"),
            wrapper_src.read_text(),
            mode=0o755,
        )


def _setup_dropbox_autostart(username: str) -> None:
    """Enable Dropbox's packaged user service for session startup."""
    home = user_home(username)

    # The packaged service uses Dropbox's Ayatana tray integration and
    # restarts the client after an unexpected exit.  Do not also launch the
    # desktop file: two Dropbox startup paths can race over the same client
    # state and the generated XDG unit has no restart policy.
    autostart_path = home / ".config/autostart/dropbox.desktop"
    if autostart_path.exists() or autostart_path.is_symlink():
        autostart_path.unlink()

    wants_dir = home / ".config/systemd/user/default.target.wants"
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "dropbox.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("/usr/lib/systemd/user/dropbox.service")

    chroot(f"chown -R {username}:{username} /home/{username}/.config/systemd/user")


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


def _install_brave_profile_preferences(username: str) -> None:
    """Seed the user's Brave profile with the requested UI defaults."""
    project_root = Path(__file__).parent.parent
    defaults_src = project_root / "config/brave_preferences.json"
    defaults = json.loads(defaults_src.read_text())
    if not isinstance(defaults, dict):
        raise ValueError(f"Brave preferences must be a JSON object: {defaults_src}")

    preferences_path = (
        user_home(username)
        / "app/Brave/.config/BraveSoftware/Brave-Browser/Default/Preferences"
    )
    if preferences_path.exists():
        try:
            preferences = json.loads(preferences_path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            logger.warning(
                "Could not update Brave preferences at %s: %s",
                preferences_path,
                error,
            )
            return
        if not isinstance(preferences, dict):
            logger.warning(
                "Could not update Brave preferences at %s: top-level JSON value "
                "is not an object",
                preferences_path,
            )
            return
    else:
        preferences = {}

    for preference_name, value in defaults.items():
        _set_nested_preference(preferences, preference_name, value)

    # Chromium stores this file as compact JSON. Preserve existing preference
    # ordering and Unicode while avoiding a large pretty-print-only rewrite.
    write_file(
        preferences_path,
        json.dumps(preferences, ensure_ascii=False, separators=(",", ":")) + "\n",
    )


def _set_nested_preference(
    preferences: dict[str, object], name: str, value: object
) -> None:
    """Set a dot-delimited preference without replacing sibling settings."""
    path = name.split(".")
    parent = preferences
    for key in path[:-1]:
        child = parent.get(key)
        if not isinstance(child, dict):
            child = {}
            parent[key] = child
        parent = child
    parent[path[-1]] = value


def _install_brave_web_apps(username: str, hostname: HostName) -> None:
    """Install managed Brave web-app launchers and their website icons."""
    home = user_home(username)
    applications_dir = home / ".local/share/applications"
    icon_dir = home / BRAVE_WEB_APP_ICON_DIR
    applications_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)

    apps = tuple(
        app
        for app in BRAVE_WEB_APPS
        if not app.desktop_only or hostname == "desktop"
    )

    current_desktop_files = {desktop_filename(app) for app in apps}
    for path in applications_dir.glob(f"{BRAVE_WEB_APP_DESKTOP_PREFIX}*.desktop"):
        if path.name not in current_desktop_files:
            path.unlink()

    current_icon_files = {icon_filename(app) for app in apps}
    for path in icon_dir.glob("*.png"):
        if path.name not in current_icon_files:
            path.unlink()

    for app in apps:
        icon_path = icon_dir / icon_filename(app)
        icon_value = f"/home/{username}/{BRAVE_WEB_APP_ICON_DIR}/{icon_path.name}"
        if not _download_brave_web_app_icon(app, icon_path):
            # Keep an older downloaded icon if one exists; otherwise use the
            # packaged Brave icon so the launcher remains usable offline.
            if not icon_path.exists():
                icon_value = "brave-desktop"

        write_file(
            applications_dir / desktop_filename(app),
            desktop_entry(app, icon_value),
        )


def _download_brave_web_app_icon(app: BraveWebApp, icon_path: Path) -> bool:
    """Download a web-app icon without making setup depend on the download."""
    favicon = favicon_url(app)
    try:
        request = Request(favicon, headers={"User-Agent": "arch-setup"})
        with urlopen(request, timeout=5) as response:
            content = response.read()
            content_type = response.headers.get_content_type()
        if not content or content_type != "image/png":
            raise ValueError(f"unexpected favicon response type: {content_type}")
        icon_path.write_bytes(content)
        return True
    except (OSError, URLError, ValueError) as error:
        logger.warning("Could not download Brave web-app icon %s: %s", favicon, error)
        return False


def _create_app_directories(username: str) -> None:
    """Create app directories that sandboxed applications expect."""
    home = user_home(username)

    # Create persistent homes for sandboxed applications.
    for app in [
        "Brave",
        "Dropbox",
        "FortiClientVPN",
        "KDEConnect",
        "Nextcloud",
        "ProtonPass",
        "ProtonVPN",
        "Signal",
        "Steam",
        "WeChat",
    ]:
        app_home = home / f"app/{app}"
        app_home.mkdir(parents=True, exist_ok=True)

    # Keep emulator homes in the synced game's private configuration tree.
    video_game_self_root = home / "cloud/Dropbox/video_game/self"
    for emulator in ["Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"]:
        (video_game_self_root / emulator).mkdir(parents=True, exist_ok=True)


def _setup_dropbox_state_paths(username: str) -> None:
    """Keep Dropbox's client state in its persistent app home."""
    home = user_home(username)
    dropbox_home = home / "app/Dropbox"
    dropbox_home.mkdir(parents=True, exist_ok=True)

    for state_dir in _DROPBOX_STATE_DIRS:
        legacy_path = home / state_dir
        app_path = dropbox_home / state_dir
        expected_target = Path("app/Dropbox") / state_dir

        if legacy_path.is_symlink():
            if legacy_path.resolve(strict=False) == app_path.resolve(strict=False):
                continue
        if legacy_path.exists() or legacy_path.is_symlink():
            if app_path.exists() or app_path.is_symlink():
                raise RuntimeError(
                    "Cannot relocate Dropbox state: both "
                    f"{legacy_path} and {app_path} exist"
                )
            legacy_path.rename(app_path)

        if not app_path.exists() and not app_path.is_symlink():
            app_path.mkdir(parents=True)
        if not legacy_path.exists() and not legacy_path.is_symlink():
            legacy_path.symlink_to(expected_target, target_is_directory=True)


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

    for app in ["KDEConnect", "Nextcloud", "Signal", "Steam", "WeChat"]:
        write_file(home / f"app/{app}/.config/kdeglobals", content)

    chroot(f"chown -R {username}:{username} /home/{username}/app")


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
        "com.libretro.RetroArch.desktop",
        "Cemu.desktop",
        "ryujinx.desktop",
        "rpcs3.desktop",
        "shadps4-qtlauncher.desktop",
        "steam.desktop",
        "com.nextcloud.desktopclient.nextcloud.desktop",
        "proton-pass.desktop",
        "proton.vpn.app.gtk.desktop",
        "signal.desktop",
        "wechat.desktop",
        "org.kde.kdeconnect.app.desktop",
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


def _setup_qbittorrent(
    username: str,
) -> None:
    """Configure qBittorrent and its user service."""
    home = user_home(username)
    app_home = home / "app/qBittorrent"
    config_dir = app_home / ".config/qBittorrent"

    conf = _generate_qbittorrent_conf(username)
    write_file(config_dir / "qBittorrent.conf", conf)

    _setup_qbittorrent_service(username, home)

    chroot(f"chown -R {username}:{username} /home/{username}/app/qBittorrent")


def _setup_qbittorrent_service(username: str, home: Path) -> None:
    """Install systemd user service for qBittorrent (runs in podman container)."""
    service = f"""[Unit]
Description=qBittorrent
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/arch-setup-qbittorrent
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


def _generate_webui_password_hash(password: str = "adminadmin") -> str:
    """Generate PBKDF2-SHA512 hash for qBittorrent Web UI password."""
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000)
    b64_key = base64.b64encode(key).decode()
    b64_salt = base64.b64encode(salt).decode()
    return f"@ByteArray(SHA512:100000:{b64_key}:{b64_salt})"


def _generate_qbittorrent_conf(username: str) -> str:
    """Generate qBittorrent.conf with functional settings.

    Downloads stay in qBittorrent's persistent application directory. GUI
    state (@ByteArray, @Size) is omitted — qBittorrent generates it on first
    launch.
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
Session\\DefaultSavePath=/config/downloads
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

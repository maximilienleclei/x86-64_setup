import errno
import json
import logging
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import URLError
from urllib.request import Request, urlopen

from config.config import STORAGE_MOUNT_ROOT
from util.brave_web_apps import (
    BRAVE_WEB_APP_DESKTOP_PREFIX,
    BRAVE_WEB_APP_ICON_DIR,
    BRAVE_WEB_APP_ICON_THEME_DIR,
    BRAVE_WEB_APPS,
    BraveWebApp,
    desktop_entry,
    desktop_filename,
    icon_filename,
    icon_theme_filename,
    icon_theme_name,
    web_app_icon_url,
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
_TAILSCALE_HOSTS = {"desktop", "macbook", "deck", "legion"}
_DROPBOX_STATE_DIRS = (".dropbox", ".dropbox-dist")
_KDE_SERVICE_CACHE_LOCALE = "en_CA.UTF-8"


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
    _install_tailscaled_wrapper(hostname)
    _install_tailscale_systray(username, hostname)
    _install_nextcloud_wrapper()
    _install_sandboxed_app_wrappers()
    _install_forticlient_wrapper(hostname)
    _disable_forticlient_autostart(hostname)
    _install_brave_wrapper()
    _install_brave_policies()
    _install_brave_web_apps(username, hostname)
    _rebuild_kde_service_cache(username)
    _create_app_directories(username)
    _setup_dropbox_state_paths(username)
    _install_dropbox_wrapper(username)
    _install_dropbox_browser_wrapper(username)
    _setup_dropbox_autostart(username)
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
        for path in (service_path, wants_path, *legacy_paths):
            if path.exists() or path.is_symlink():
                path.unlink()
        return

    project_root = Path(__file__).parent.parent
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


def _install_dropbox_wrapper(username: str) -> None:
    """Run Dropbox in a private HOME namespace with no real-home state paths."""
    wrapper = f'''#!/bin/bash
dropbox_home="/home/{username}/app/Dropbox"
if [ "$#" -eq 0 ] && [ -x "$dropbox_home/.dropbox-dist/dropboxd" ]; then
    dropbox_entry="$dropbox_home/.dropbox-dist/dropboxd"
else
    dropbox_entry="/usr/bin/dropbox"
fi

if ! command -v bwrap >/dev/null 2>&1; then
    echo "Dropbox requires bubblewrap to keep state out of /home/{username}" >&2
    exit 1
fi

# Dropbox resolves its account home through passwd(5) for .dropbox even when
# HOME is overridden. Hide the real home in a mount namespace and expose only
# the app and synced trees it needs. The two virtual links below point the
# passwd-derived state paths back into the private app home.
bwrap_args=(
    --bind / /
    # Provide standard device nodes such as /dev/null. The browser launched
    # for Dropbox sign-in runs another bubblewrap sandbox and also needs the
    # host DRM devices for GPU initialization, bound below when available.
    --dev /dev
    --tmpfs "/home/{username}"
    --dir "/home/{username}/app"
    --bind "/home/{username}/app" "/home/{username}/app"
    --dir "/home/{username}/cloud"
    --bind "/home/{username}/cloud" "/home/{username}/cloud"
    --dir "/home/{username}/Downloads"
    --symlink "$dropbox_home/.dropbox" "/home/{username}/.dropbox"
    --symlink "$dropbox_home/.dropbox-dist" "/home/{username}/.dropbox-dist"
    --setenv HOME "$dropbox_home"
    --setenv XDG_CONFIG_HOME "$dropbox_home/.config"
    --setenv XDG_DATA_HOME "$dropbox_home/.local/share"
    --setenv XDG_CACHE_HOME "$dropbox_home/.cache"
    --setenv XDG_STATE_HOME "$dropbox_home/.local/state"
    --setenv XDG_CURRENT_DESKTOP X-Generic
    --setenv BROWSER /usr/local/bin/arch-setup-dropbox-browser
    --chdir "$dropbox_home"
    --die-with-parent
    --new-session
)
if [ -d "/home/{username}/Downloads" ]; then
    bwrap_args+=(
        --bind "/home/{username}/Downloads" "/home/{username}/Downloads"
    )
fi
if [ -d "/dev/dri" ]; then
    bwrap_args+=(
        --dev-bind "/dev/dri" "/dev/dri"
    )
fi

exec bwrap "${{bwrap_args[@]}}" -- "$dropbox_entry" "$@"
'''
    write_file(build_path("/usr/local/bin/dropbox"), wrapper, mode=0o755)


def _install_dropbox_browser_wrapper(username: str) -> None:
    """Open Dropbox sign-in URLs in the user's normal Brave profile."""
    wrapper = f'''#!/bin/sh
export HOME="/home/{username}"
export XDG_CONFIG_HOME="/home/{username}/.config"
export XDG_DATA_HOME="/home/{username}/.local/share"
exec /usr/local/bin/brave "$@"
'''
    write_file(
        build_path("/usr/local/bin/arch-setup-dropbox-browser"),
        wrapper,
        mode=0o755,
    )


def _setup_dropbox_autostart(username: str) -> None:
    """Enable Dropbox without placing startup files in the user's home."""
    home = user_home(username)

    # Dropbox may recreate this desktop file when it starts. With HOME pointed
    # at app/Dropbox, any new copy is outside the real home, but remove the
    # legacy copy from previous setups now.
    autostart_path = home / ".config/autostart/dropbox.desktop"
    if autostart_path.exists() or autostart_path.is_symlink():
        autostart_path.unlink()

    # Remove the per-user enablement written by the old setup. The service
    # itself is installed and enabled globally below, so no Dropbox-named
    # entry is needed below /home/{username}.
    user_wants_path = home / (
        ".config/systemd/user/default.target.wants/dropbox.service"
    )
    if user_wants_path.exists() or user_wants_path.is_symlink():
        user_wants_path.unlink()

    _setup_dropbox_browser_handler(username)

    service_content = f"""[Unit]
Description=Dropbox
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
Environment=HOME=/home/{username}/app/Dropbox
Environment=XDG_CONFIG_HOME=/home/{username}/app/Dropbox/.config
Environment=XDG_DATA_HOME=/home/{username}/app/Dropbox/.local/share
Environment=XDG_CACHE_HOME=/home/{username}/app/Dropbox/.cache
Environment=XDG_STATE_HOME=/home/{username}/app/Dropbox/.local/state
Environment=XDG_CURRENT_DESKTOP=X-Generic
Environment=BROWSER=/usr/local/bin/arch-setup-dropbox-browser
ExecStart=/usr/local/bin/dropbox
ExecReload=/bin/kill -HUP $MAINPID
KillMode=control-group
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path("/etc/systemd/user/dropbox.service")
    write_file(service_path, service_content)

    # systemctl --user cannot be used in the build chroot. A global user-unit
    # enablement starts this service with the graphical session's imported
    # DISPLAY/WAYLAND_DISPLAY environment, without creating a per-user
    # enablement link.
    wants_dir = build_path("/etc/systemd/user/graphical-session.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "dropbox.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../dropbox.service")

    # Older images started Dropbox from default.target, before the graphical
    # session had imported its display environment. Remove that early-start
    # link when updating an existing installation.
    legacy_symlink_path = build_path(
        "/etc/systemd/user/default.target.wants/dropbox.service"
    )
    if legacy_symlink_path.exists() or legacy_symlink_path.is_symlink():
        legacy_symlink_path.unlink()


def _setup_dropbox_browser_handler(username: str) -> None:
    """Give Dropbox's private HOME its own Brave URL association."""
    dropbox_home = user_home(username) / "app/Dropbox"
    desktop_path = dropbox_home / ".local/share/applications/dropbox-brave.desktop"
    desktop_content = """[Desktop Entry]
Type=Application
Name=Brave
Exec=/usr/local/bin/arch-setup-dropbox-browser %U
Terminal=false
MimeType=text/html;text/xml;application/xhtml+xml;x-scheme-handler/http;x-scheme-handler/https;
"""
    write_file(desktop_path, desktop_content)

    mimeapps_path = dropbox_home / ".config/mimeapps.list"
    defaults = {
        "application/xhtml+xml": "dropbox-brave.desktop",
        "text/html": "dropbox-brave.desktop",
        "text/xml": "dropbox-brave.desktop",
        "x-scheme-handler/http": "dropbox-brave.desktop",
        "x-scheme-handler/https": "dropbox-brave.desktop",
    }
    existing = mimeapps_path.read_text() if mimeapps_path.exists() else ""
    lines = existing.splitlines()
    section_start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.strip().lower() == "[default applications]"
        ),
        None,
    )
    if section_start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[Default Applications]")
        lines.extend(
            f"{mime_type}={desktop_id}"
            for mime_type, desktop_id in defaults.items()
        )
    else:
        section_end = next(
            (
                index
                for index in range(section_start + 1, len(lines))
                if lines[index].strip().startswith("[")
            ),
            len(lines),
        )
        section_lines = lines[section_start + 1 : section_end]
        seen: set[str] = set()
        updated_section: list[str] = []
        for line in section_lines:
            key = line.split("=", 1)[0].strip() if "=" in line else ""
            if key not in defaults:
                updated_section.append(line)
                continue
            if key in seen:
                continue
            updated_section.append(f"{key}={defaults[key]}")
            seen.add(key)
        updated_section.extend(
            f"{mime_type}={desktop_id}"
            for mime_type, desktop_id in defaults.items()
            if mime_type not in seen
        )
        lines = lines[: section_start + 1] + updated_section + lines[section_end:]

    write_file(mimeapps_path, "\n".join(lines).rstrip() + "\n")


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
    icon_theme_dir = home / BRAVE_WEB_APP_ICON_THEME_DIR
    applications_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)
    icon_theme_dir.mkdir(parents=True, exist_ok=True)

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

    current_icon_theme_files = {icon_theme_filename(app) for app in apps}
    for path in icon_theme_dir.glob(f"{BRAVE_WEB_APP_DESKTOP_PREFIX}*.png"):
        if path.name not in current_icon_theme_files:
            path.unlink()

    for app in apps:
        icon_path = icon_dir / icon_filename(app)
        if not icon_path.is_file():
            # Keep an older downloaded icon if one exists; otherwise use the
            # packaged Brave icon so the launcher remains usable offline.
            _download_brave_web_app_icon(app, icon_path)

        icon_theme_path = icon_theme_dir / icon_theme_filename(app)
        icon_value = "brave-desktop"
        if icon_path.is_file():
            try:
                shutil.copyfile(icon_path, icon_theme_path)
                icon_value = icon_theme_name(app)
            except OSError as error:
                logger.warning(
                    "Could not install Brave web-app icon %s: %s",
                    icon_theme_path,
                    error,
                )
        elif icon_theme_path.exists():
            icon_theme_path.unlink()

        write_file(
            applications_dir / desktop_filename(app),
            desktop_entry(app, icon_value),
        )


def _rebuild_kde_service_cache(username: str) -> None:
    """Refresh KDE's service cache after installing user desktop files."""
    chroot_user(
        "env "
        f"LANG={_KDE_SERVICE_CACHE_LOCALE} "
        f"LC_ALL={_KDE_SERVICE_CACHE_LOCALE} "
        "kbuildsycoca6 --noincremental",
        username,
    )


def _download_brave_web_app_icon(app: BraveWebApp, icon_path: Path) -> bool:
    """Download a web-app icon without making setup depend on the download.

    The caller only invokes this for a missing icon.  Keeping the downloaded
    file means a later setup cannot replace a user's established app icon with
    a new favicon chosen by the website.
    """
    favicon = web_app_icon_url(app)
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
        "Cemu",
        "Dropbox",
        "FortiClientVPN",
        "KDEConnect",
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


def _setup_dropbox_state_paths(username: str) -> None:
    """Keep all Dropbox state and update artifacts in its app-local HOME."""
    home = user_home(username)
    dropbox_home = home / "app/Dropbox"
    dropbox_home.mkdir(parents=True, exist_ok=True)

    for state_dir in _DROPBOX_STATE_DIRS:
        legacy_path = home / state_dir
        app_path = dropbox_home / state_dir
        _relocate_dropbox_directory(legacy_path, app_path)

    # Dropbox's updater leaves these names when it replaces an installation.
    # Relocate real directories into the private app home and remove only the
    # known stale symlink produced by the previous symlink-based setup.
    expected_dist = dropbox_home / ".dropbox-dist"
    for pattern in (".dropbox-dist-old-*", ".dropbox-dist-tmp-*"):
        for legacy_path in sorted(home.glob(pattern)):
            if legacy_path.is_symlink():
                if legacy_path.resolve(strict=False) == expected_dist.resolve(
                    strict=False
                ):
                    legacy_path.unlink()
                    logger.info("Removed stale Dropbox updater link %s", legacy_path)
                    continue
                raise RuntimeError(
                    f"Cannot relocate unexpected Dropbox updater link {legacy_path}"
                )
            _relocate_dropbox_directory(
                legacy_path, dropbox_home / legacy_path.name
            )


def _relocate_dropbox_directory(source: Path, target: Path) -> None:
    """Move a Dropbox directory into app storage without merging conflicts."""
    if source.is_symlink():
        if source.resolve(strict=False) == target.resolve(strict=False):
            source.unlink()
            logger.info("Removed Dropbox compatibility link %s", source)
            return
        raise RuntimeError(f"Cannot relocate unexpected Dropbox link {source}")

    if not source.exists():
        if not target.exists() and not target.is_symlink():
            target.mkdir(parents=True, exist_ok=True)
        return
    if not source.is_dir():
        raise RuntimeError(f"Cannot relocate non-directory Dropbox path {source}")

    if target.is_symlink():
        raise RuntimeError(f"Cannot relocate Dropbox state: target is a link {target}")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        logger.info("Relocated Dropbox directory %s to %s", source, target)
        return
    if not target.is_dir():
        raise RuntimeError(
            f"Cannot relocate Dropbox state: target is not a directory {target}"
        )

    for child in source.iterdir():
        destination = target / child.name
        if destination.exists() or destination.is_symlink():
            raise RuntimeError(
                "Cannot relocate Dropbox state: both "
                f"{child} and {destination} exist"
            )
        shutil.move(str(child), str(destination))
    source.rmdir()
    logger.info("Merged Dropbox directory %s into %s", source, target)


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

import json
import logging
import os
import shlex
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from build.he_upstream_packages import github_release
from config.apps import app_home_names, qt_dark_theme_app_names
from config.config import STORAGE_MOUNT_ROOT
from util.shell import (
    PROJECT_ROOT, build_path, chroot, chroot_user, copy_project_file, read_project_file, user_home, write_file,
)


# Proton Drive's folder is the home (its consume, exist, produce); before, it was here
_FORMER_PROTON_DRIVE = "cloud/Proton Drive"
_LUDUSAVI_BACKUP_RELATIVE_PATH = "consume/play/digital/app/Ludusavi"
_RETROARCH_DATA_RELATIVE_PATH = "consume/play/digital/app/RetroArch"
# Where it was before: links to it are moved to the new place.
_RETROARCH_FORMER_RELATIVE_PATHS = (
    f"{_FORMER_PROTON_DRIVE}/consume/play/digital/app/RetroArch",
    f"{_FORMER_PROTON_DRIVE}/consume/play/digital/self/RetroArch",
    f"{_FORMER_PROTON_DRIVE}/consume/play/digital/RetroArch",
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
        chroot(f"chown {username}:{username} {shlex.quote(f'/home/{username}/app/{app}')}")


# system/pcsx2/memcards and bios: the PS2 cores' memory cards (ParaLLEl PS2 here, ARMSX2 on the Android
# devices keep Mcd001.ps2 there, every game on it) and BIOS, on every machine and device the same.
# system/Cemu: the Wii U core's keys (keys.txt), shared fonts and graphic packs (its data, mlc01,
# is in saves/Cemu).
# system/rpcs3, system/xemu, system/Xenia-Edge: all the PS3, Xbox and Xbox 360 cores keep (game
# data, saves, firmware, the Xbox's hard disk image)
_RETROARCH_CORE_SYSTEM_DIRS = ("system/Cemu", "system/rpcs3", "system/xemu", "system/Xenia-Edge")
# config, shaders: the per-platform looks and settings (shader presets, core options, overrides,
# remaps) and the shaders they use, the same folder the Android devices' RetroArch reads (a preset
# refers to its shaders by ../shaders/..., which works on either)
_RETROARCH_SHARED_DIRS = ("saves", "config", "shaders", "system/pcsx2/memcards", "system/pcsx2/bios", *_RETROARCH_CORE_SYSTEM_DIRS)
# The links into Proton Drive of the apps' homes (in ~/app: kept across builds): the boot's
# move of the layout before repoints them too (config/setup/home_layout/home_layout.py LINKS)
PROTON_DRIVE_LINKS = (
    *(f"app/RetroArch/.config/retroarch/{name}" for name in _RETROARCH_SHARED_DIRS),
    "app/qBittorrent/.local/share/qBittorrent/BT_backup",
)
# The buildbot's PPSSPP core (build/hd_retroarch_cores.py) reads its fonts and
# firmware files from RetroArch's system/PPSSPP: those of ppsspp-assets.
_PPSSPP_ASSETS = Path("/usr/share/ppsspp/assets")
# RetroArch's settings the build sets only where its config has none of its own: Vulkan, which the
# Xbox 360 core needs (Xenia Edge's notes) and the PS3 and Wii U cores use, as on the Android devices
_RETROARCH_DEFAULTS = {"video_driver": "vulkan"}
# RetroArch's settings that keep save states off (config/app/RetroArch/no-save-states.cfg)
NO_SAVE_STATES = "/usr/local/share/x86-64-setup/retroarch/no-save-states.cfg"
# The PCs' settings that make the shared folder apply (config/app/RetroArch/pc-settings.cfg)
PC_SETTINGS = "/usr/local/share/x86-64-setup/retroarch/pc-settings.cfg"
# A PC's own shader presets and content folder options (config/host/<host>/retroarch/), which
# config/app/RetroArch/RetroArch.sh puts over the shared folder's of the same name: the best presets
# that PC holds full speed with, the DS and 3DS screens laid out for its screen
HOST_PRESETS = "/usr/local/share/x86-64-setup/retroarch/host-presets"


def _set_missing_settings(config: Path, settings: dict[str, str]) -> None:
    """Add the settings a RetroArch config file lacks; those it has stay as they are."""
    lines = config.read_text().splitlines() if config.is_file() else []
    have = {line.split("=", 1)[0].strip() for line in lines if "=" in line}
    lines += [f'{key} = "{value}"' for key, value in settings.items() if key not in have]
    config.write_text("".join(f"{line}\n" for line in lines))


def _layout_here(target: Path) -> bool:
    """Whether the running system shows Proton Drive's folders in the home (~/consume...): the
    target's top-level folder there. A machine on the layout before (~/cloud/Proton Drive) has none."""
    parts = target.parts  # ("/", "home", "<user>", "consume", ...)
    return len(parts) < 4 or Path(*parts[:4]).is_dir()


def _link_into_proton_drive(
    local: Path, target: Path, former: tuple[Path, ...] = ()
) -> None:
    """Make ``local`` a link to ``target``, a folder in Proton Drive.

    A link to one of the ``former`` places of ``target`` is replaced.

    Nothing is created in Proton Drive during the build: root's files there
    would be uploaded, and the folder may not be synced on this machine yet.
    Local state that is not a link yet is kept next to it.
    """
    if local.is_symlink():
        link = Path(os.path.normpath(local.parent / local.readlink()))
        # An older build's relative link resolves to a path in the build root.
        if link == target or link == build_path(str(target)):
            return
        if not any(link in (place, build_path(str(place))) for place in former):
            raise RuntimeError(f"Cannot use {local}: it points to {link}")
        if not _layout_here(target):
            # ~/app is the running system's too: this machine is still on the layout before (Proton
            # Drive's folder in ~/cloud), so the link stays where its files are until the boot moves it
            # (config/setup/home_layout/home_layout.py), or the app would lose them until then
            return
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
    """Keep RetroArch's own settings (retroarch.cfg) local; link saves, the per-platform
    settings and shaders, and the PS2 memory cards and BIOS into Proton Drive.

    Also gives the PPSSPP core its files (``_PPSSPP_ASSETS``) unless system/PPSSPP
    already holds some.
    """
    home = user_home(username)
    app_data = home / "app/RetroArch/.config/retroarch"

    if app_data.is_symlink() or (app_data.exists() and not app_data.is_dir()):
        raise RuntimeError(f"Cannot use RetroArch data path: {app_data}")
    app_data.mkdir(parents=True, exist_ok=True)

    for name in _RETROARCH_SHARED_DIRS:
        user = Path(f"/home/{username}")
        _link_into_proton_drive(
            app_data / name,
            user / _RETROARCH_DATA_RELATIVE_PATH / name,
            former=tuple(user / former / name for former in _RETROARCH_FORMER_RELATIVE_PATHS),
        )
    _set_missing_settings(app_data / "retroarch.cfg", _RETROARCH_DEFAULTS)
    # No save states: config/app/RetroArch/RetroArch.sh appends it at every launch
    copy_project_file("config/app/RetroArch/no-save-states.cfg", build_path(NO_SAVE_STATES), mode=0o644)
    # Shaders on, the shared system folder: config/app/RetroArch/RetroArch.sh appends it too
    copy_project_file("config/app/RetroArch/pc-settings.cfg", build_path(PC_SETTINGS), mode=0o644)
    ppsspp = app_data / "system/PPSSPP"
    if not ppsspp.exists() and not ppsspp.is_symlink():
        ppsspp.parent.mkdir(parents=True, exist_ok=True)
        ppsspp.symlink_to(_PPSSPP_ASSETS, target_is_directory=True)

    # ``app_data`` is a host-side build path, while ``chroot`` resolves
    # absolute paths from the target root.
    chroot(
        f"chown -R {username}:{username} "
        f"/home/{username}/app/RetroArch/.config/retroarch"
    )


def setup_retroarch_host_presets(hostname: str) -> None:
    """Install this PC's own RetroArch shader presets and content folder options, if it has any
    (doc/RECIPES.md, "Choose a platform's look in RetroArch"): laid out as RetroArch's config folder."""
    presets = PROJECT_ROOT / "config/host" / hostname / "retroarch"
    for preset in sorted(p for p in presets.rglob("*") if p.suffix in (".slangp", ".opt")):
        relative = preset.relative_to(presets).as_posix()
        copy_project_file(preset.relative_to(PROJECT_ROOT).as_posix(), build_path(f"{HOST_PRESETS}/{relative}"), mode=0o644)


def install_vscodium_extensions(username: str) -> None:
    """Install CSV support into the persistent home used by the VSCodium wrapper."""
    app_home = f"/home/{username}/app/VSCodium"
    chroot_user(
        f"/usr/bin/codium --user-data-dir {app_home}/.config/VSCodium "
        f"--extensions-dir {app_home}/.vscode-oss/extensions "
        "--install-extension repreng.csv",
        username,
    )


def setup_ludusavi(username: str) -> None:
    """Set the backup paths in Ludusavi's config in its app home."""
    home = user_home(username)
    app_config = home / "app/Ludusavi/.config/ludusavi"

    app_config.mkdir(parents=True, exist_ok=True)
    backup = Path(f"/home/{username}/{_LUDUSAVI_BACKUP_RELATIVE_PATH}")
    if not _layout_here(backup):
        # The running system's settings too: on the layout before, its folder stays where it is until
        # the boot moves the layout (config/setup/home_layout/home_layout.py names it where it is then)
        backup = Path(f"/home/{username}/{_FORMER_PROTON_DRIVE}/{_LUDUSAVI_BACKUP_RELATIVE_PATH}")
    _set_ludusavi_backup_paths(app_config / "config.yaml", str(backup))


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


def install_native_cli_tools(username: str) -> None:
    """Install Claude Code, Codex and Pi with their upstream installers."""
    claude_home = shlex.quote(f"/home/{username}/app/Claude Code")
    codex_home = f"/home/{username}/app/Codex CLI"

    chroot_user(f"mkdir -p {claude_home} {shlex.quote(codex_home)}", username)
    chroot_user(
        f"curl -fsSL https://claude.ai/install.sh | env HOME={claude_home} bash",
        username,
    )
    chroot_user(
        "curl -fsSL https://chatgpt.com/codex/install.sh | "
        f"env CODEX_HOME={shlex.quote(codex_home)} CODEX_INSTALL_DIR={shlex.quote(codex_home + '/bin')} "
        "CODEX_NON_INTERACTIVE=1 sh",
        username,
    )
    _remove_codex_installer_path(username)
    chroot_user("python3 /usr/local/lib/x86-64-setup-pi/pi.py --install-runtime", username)



def setup_claude_code_settings(username: str) -> None:
    """Set Claude Code's settings of config/app/Claude Code/settings.json in its settings file
    (~/app/Claude Code/.claude/settings.json); those it set itself (/config) stay."""
    settings_dir = user_home(username) / "app/Claude Code/.claude"
    settings_path = settings_dir / "settings.json"
    settings = json.loads(settings_path.read_text()) if settings_path.is_file() else {}
    _merge_json(settings, json.loads(read_project_file("config/app/Claude Code/settings.json")))
    write_file(settings_path, json.dumps(settings, indent=2) + "\n")
    chroot(f"chown {username}:{username} {shlex.quote(f'/home/{username}/app/Claude Code/.claude')} "
           f"{shlex.quote(f'/home/{username}/app/Claude Code/.claude/settings.json')}")


def _merge_json(base: dict, over: dict) -> None:
    """Set every key of ``over`` in ``base``, objects merged key by key (``over`` wins)."""
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge_json(base[key], value)
        else:
            base[key] = value

_PROTON_SETUP = "/usr/local/lib/x86-64-setup-proton/setup.sh"


def setup_proton(username: str) -> None:
    """Fill ~/app/Proton (the Proton sandbox's home, config/app/Proton/Proton.sh) with the newest
    Proton build (config/app/Proton/upstream.toml) and umu's runtime: config/app/Proton/setup.sh.
    When the project can't be asked, with the builds already there."""
    folder = Path(_PROTON_SETUP).parent
    copy_project_file("config/app/Proton/setup.sh", build_path(_PROTON_SETUP), mode=0o755)
    copy_project_file("config/app/Proton/drop_old_versions.py", build_path(str(folder / "drop_old_versions.py")))
    command = _PROTON_SETUP
    try:
        newest = github_release(tomllib.loads(read_project_file("config/app/Proton/upstream.toml"))).sources["proton"]
        if not newest.sha256:
            raise LookupError("no checksum published")
        command = shlex.join([_PROTON_SETUP, newest.url, newest.sha256])
    except (OSError, LookupError, ValueError) as error:
        logging.warning("GE-Proton's newest release: %s; Proton stays as it is", error)
    chroot_user(command, username)


def setup_proton_upscalers(username: str, upgrade: str) -> None:
    """Fill GE-Proton's cache with the newest upscaler files of the machine's upgrade (config/hosts.py
    UPSCALER_UPGRADES): config/app/Proton/upscalers.py. Games started offline get them from there."""
    script = str(Path(_PROTON_SETUP).parent / "upscalers.py")
    copy_project_file("config/app/Proton/upscalers.py", build_path(script))
    chroot_user(shlex.join(["python3", "-I", script, f"/home/{username}/app/Proton", upgrade]), username)


def _remove_codex_installer_path(username: str) -> None:
    """Keep the raw Codex binary behind the app wrapper in shell PATH.

    The native installer adds its CODEX_INSTALL_DIR to shell startup files.
    That would bypass /usr/local/bin/codex, which is responsible for setting
    CODEX_HOME to the app-local directory.
    """
    home = user_home(username)
    codex_path_line = f'export PATH="/home/{username}/app/Codex CLI/bin:$PATH"'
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
        shlex.quote(f"/home/{username}/app/{app}/.config/kdeglobals") for app in apps
    ]
    chroot(f"chown {username}:{username} " + " ".join(config_files))


def setup_steam_library_dirs(
    username: str,
    volume_storage: list["VolumeStorageConfig"],
) -> None:
    """Create storage mount directories inside Steam's sandbox home."""
    home = user_home(username)
    for storage_name in (storage.directory_name for storage in volume_storage):
        (home / f"app/Steam/{STORAGE_MOUNT_ROOT}/{storage_name}/play/steam").mkdir(
            parents=True, exist_ok=True
        )


PROTON_VPN_INTERFACE = "proton0"  # The WireGuard interface Proton VPN makes


def setup_qbittorrent(
    username: str,
    hostname: str,
) -> None:
    """Configure the native qBittorrent GUI and its tray behavior."""
    home = user_home(username)
    app_home = home / "app/qBittorrent"
    config_dir = app_home / ".config/qBittorrent"
    data_dir = app_home / ".local/share/qBittorrent"
    state = Path(f"/home/{username}/consume/app/qBittorrent") / hostname
    formers = tuple(  # Before
        Path(f"/home/{username}/{_FORMER_PROTON_DRIVE}/{place}") / hostname
        for place in ("consume/app/qBittorrent", "consume/qBittorrent")
    )

    if config_dir.is_symlink() or (config_dir.exists() and not config_dir.is_dir()):
        raise RuntimeError(f"Cannot use qBittorrent configuration directory: {config_dir}")
    config_dir.mkdir(parents=True, exist_ok=True)
    _link_into_proton_drive(data_dir / "BT_backup", state, former=formers)

    # Keep both downloads and the native qBittorrent GUI profile in the
    # persistent application tree.
    (app_home / "downloads").mkdir(parents=True, exist_ok=True)

    conf_path = config_dir / "qBittorrent.conf"
    existing = conf_path.read_text(encoding="utf-8") if conf_path.is_file() else ""
    layout = read_project_file("config/app/qBittorrent/qBittorrent.layout.conf")
    # What qBittorrent saved stays (its window, the forwarded port), except what the
    # build sets: its settings and the torrent list's layout (columns, sorting).
    conf = _merge_qt_ini(_merge_qt_ini(existing, layout), _generate_qbittorrent_conf(username))
    write_file(conf_path, conf)

    chroot(
        f"chown -R {username}:{username} /home/{username}/app/qBittorrent"
    )


def _parse_qt_ini(text: str) -> dict[str, dict[str, str]]:
    """Qt's INI (QSettings): section -> key -> raw value, in order; comments dropped."""
    sections: dict[str, dict[str, str]] = {}
    current = sections.setdefault("General", {})
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith((";", "#")):
            continue
        if line.startswith("[") and line.rstrip().endswith("]"):
            current = sections.setdefault(line.strip()[1:-1], {})
            continue
        key, separator, value = line.partition("=")
        if separator:
            current[key] = value
    return sections


def _merge_qt_ini(base: str, over: str) -> str:
    """``base`` with every key of ``over`` set (``over`` wins), as Qt INI text."""
    merged = _parse_qt_ini(base)
    for section, keys in _parse_qt_ini(over).items():
        merged.setdefault(section, {}).update(keys)
    return "\n".join(
        f"[{section}]\n" + "".join(f"{key}={value}\n" for key, value in keys.items())
        for section, keys in merged.items()
        if keys
    )


def _generate_qbittorrent_conf(username: str) -> str:
    """Generate qBittorrent.conf with functional settings.

    The native GUI starts hidden in the system tray. Downloads stay in
    qBittorrent's persistent application directory. Torrent traffic only goes
    through Proton VPN's interface: none before it connects or while it
    reconnects.

    Seeding is gentle on hard disks: queueing keeps few torrents active, few
    upload slots keep reads long, the upload limit (KiB/s) keeps a year of
    seeding near a desktop drive's rated workload. A torrent downloads straight
    into its save path: a separate folder for unfinished torrents made a
    torrent that a recheck found short of a few pieces move there whole, and
    back once done (tens of GB copied between drives each way).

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
Session\\GlobalUPSpeedLimit=1024
Session\\IgnoreSlowTorrentsForQueueing=false
Session\\Interface={PROTON_VPN_INTERFACE}
Session\\InterfaceAddress=
Session\\InterfaceName={PROTON_VPN_INTERFACE}
Session\\MaxActiveTorrents=8
Session\\MaxActiveUploads=5
Session\\MaxUploads=10
Session\\Preallocation=true
Session\\QueueingSystemEnabled=true
Session\\StartPaused=false
Session\\TempPathEnabled=false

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

[Toolbar]
textPosition=0

[WebUI]
Enabled=false

[RSS]
AutoDownloader\\DownloadRepacks=true
AutoDownloader\\SmartEpisodeFilter=s(\\\\d+)e(\\\\d+), (\\\\d+)x(\\\\d+), "(\\\\d{{4}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}})", "(\\\\d{{1,2}}[.\\\\-]\\\\d{{1,2}}[.\\\\-]\\\\d{{4}})"
"""

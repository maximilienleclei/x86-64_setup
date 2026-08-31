import logging
import shutil
from pathlib import Path

from util.shell import write_file, build_path, user_home

logger = logging.getLogger(__name__)

_DROPBOX_STATE_DIRS = (".dropbox", ".dropbox-dist")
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

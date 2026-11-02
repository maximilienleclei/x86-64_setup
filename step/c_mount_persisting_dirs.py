import logging
import shlex

from util.shell import run_cmd, write_file, build_path, BUILD_ROOT

logger = logging.getLogger(__name__)

_DROPBOX_STATE_DIRS = (".dropbox", ".dropbox-dist")


def c_mount_persisting_dirs(
    persisting_dirs: list[str],
    username: str,
    legacy_username: str | None = None,
) -> None:
    """
    Phase 1 of persistence setup: Create directories and bind mount them.
    This runs BEFORE d_setup_os_core so pacman cache is available during pacstrap.
    """
    _migrate_persistent_home(legacy_username, username)
    _migrate_legacy_dropbox_state(persisting_dirs, username)
    _migrate_legacy_ludusavi_backups(username)
    _mkdir_bind_persistence_dirs(persisting_dirs, username)
    _generate_persist_mount_script(persisting_dirs, username)


def _migrate_persistent_home(
    legacy_username: str | None, username: str
) -> None:
    """Move persistent home data when the configured username changes."""
    if not legacy_username or legacy_username == username:
        return

    old_home = BUILD_ROOT / "persist/home" / legacy_username
    new_home = BUILD_ROOT / "persist/home" / username
    if not old_home.exists():
        return
    if new_home.exists():
        raise RuntimeError(
            f"Cannot migrate persistent home: both {old_home} and {new_home} exist"
        )

    new_home.parent.mkdir(parents=True, exist_ok=True)
    old_home.rename(new_home)
    logger.info("Migrated persistent home %s to %s", old_home, new_home)


def _expand_path(dir_path: str, username: str) -> str:
    """Expand ~ and relative paths to absolute paths."""
    if dir_path.startswith("~"):
        return f"/home/{username}{dir_path[1:]}"
    elif not dir_path.startswith("/"):
        return f"/home/{username}/{dir_path}"
    return dir_path


def _migrate_legacy_dropbox_state(
    persisting_dirs: list[str], username: str
) -> None:
    """Move Dropbox state from home dot-directories into its app home."""
    configured_paths = {
        _expand_path(dir_path, username).rstrip("/")
        for dir_path in persisting_dirs
    }
    app_path = f"/home/{username}/app"
    dropbox_app_path = f"{app_path}/Dropbox"
    if app_path not in configured_paths and dropbox_app_path not in configured_paths:
        return

    persistent_home = BUILD_ROOT / "persist/home" / username
    dropbox_home = persistent_home / "app/Dropbox"

    for state_dir in _DROPBOX_STATE_DIRS:
        legacy_path = persistent_home / state_dir
        new_path = dropbox_home / state_dir
        if not legacy_path.exists() and not legacy_path.is_symlink():
            continue
        if new_path.exists() or new_path.is_symlink():
            raise RuntimeError(
                "Cannot migrate Dropbox state: both "
                f"{legacy_path} and {new_path} exist"
            )

        new_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.rename(new_path)
        logger.info("Migrated Dropbox state %s to %s", legacy_path, new_path)


def _migrate_legacy_ludusavi_backups(username: str) -> None:
    """Move Ludusavi backups into the Dropbox-backed application tree."""
    persistent_home = BUILD_ROOT / "persist/home" / username
    target = persistent_home / (
        "cloud/Dropbox/consume/play/digital/self/Ludusavi"
    )
    legacy_paths = (
        persistent_home / "ludusavi-backup",
        persistent_home / "app/Ludusavi/ludusavi-backup",
    )

    for legacy_path in legacy_paths:
        if not legacy_path.exists() and not legacy_path.is_symlink():
            continue

        if target.exists() or target.is_symlink():
            if legacy_path.is_dir() and not any(legacy_path.iterdir()):
                legacy_path.rmdir()
                continue
            raise RuntimeError(
                "Cannot migrate Ludusavi backups: both "
                f"{legacy_path} and {target} exist"
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.rename(target)
        logger.info("Migrated Ludusavi backups %s to %s", legacy_path, target)


def _mkdir_bind_persistence_dirs(persisting_dirs: list[str], username: str) -> None:
    """Create directories and bind mount them from persist to build."""
    for dir_path in persisting_dirs:
        expanded = _expand_path(dir_path, username)
        persist_path = BUILD_ROOT / f"persist{expanded}"
        build_path_dir = BUILD_ROOT / expanded.lstrip("/")

        persist_path.mkdir(parents=True, exist_ok=True)
        build_path_dir.mkdir(parents=True, exist_ok=True)
        run_cmd(
            "mount --bind "
            f"{shlex.quote(str(persist_path))} "
            f"{shlex.quote(str(build_path_dir))}"
        )


def _generate_cleanup_bash_section(expanded_paths: list[str]) -> str:
    """Generate the bash cleanup functions and invocation."""
    dirs_array = "\n".join(f'    "{path}"' for path in expanded_paths)

    return f"""# Current directories (embedded at build time)
CURRENT_DIRS=(
{dirs_array}
)

# Check if path is a configured directory
is_configured() {{
    local path="$1"
    # The initramfs restores this file before the regular bind mounts.
    [[ "$path" == /etc/machine-id ]] && return 0
    for configured in "${{CURRENT_DIRS[@]}}"; do
        [[ "$path" == "$configured" ]] && return 0
    done
    return 1
}}

# Check if path is an ancestor of any configured directory
is_ancestor_of_configured() {{
    local path="$1"
    [[ "/etc/machine-id" == "$path"/* ]] && return 0
    for configured in "${{CURRENT_DIRS[@]}}"; do
        [[ "$configured" == "$path"/* ]] && return 0
    done
    return 1
}}

# Recursively clean unconfigured directories
cleanup_recursive() {{
    local persist_path="$1"
    local logical_path="${{persist_path#/persist}}"

    # If this exact path is configured, keep it entirely
    if is_configured "$logical_path"; then
        return
    fi

    # If this is an ancestor of a configured path, recurse into children
    if is_ancestor_of_configured "$logical_path"; then
        for child in "$persist_path"/*; do
            [[ -e "$child" ]] && cleanup_recursive "$child"
        done
        return
    fi

    # Not configured and not an ancestor - delete it
    echo "Removing unconfigured directory: $persist_path"
    rm -rf "$persist_path"
}}

# Clean up any directories in /persist that aren't in current config
if [[ ${{#CURRENT_DIRS[@]}} -eq 0 ]]; then
    echo "ERROR: No directories configured - refusing to clean (would wipe everything)"
    exit 1
fi

echo "Cleaning unconfigured directories from /persist..."
for item in /persist/*; do
    [[ -e "$item" ]] && cleanup_recursive "$item"
done"""


def _generate_mount_commands(expanded_paths: list[str]) -> str:
    """Generate the bash mount commands for each persisting directory."""
    commands = []
    for expanded in expanded_paths:
        persist_path = f"/persist{expanded}"
        commands.append(f'mkdir -p "{persist_path}" "{expanded}" && mount --bind "{persist_path}" "{expanded}"')
    return "\n".join(commands)


def _generate_persist_mount_script(persisting_dirs: list[str], username: str) -> None:
    """Generate the runtime script that mounts persisting directories after boot."""
    expanded_paths = [_expand_path(dir_path, username) for dir_path in persisting_dirs]

    script_content = f"""#!/bin/bash
set -e

# Ensure persist partition is available
if ! mountpoint -q /persist; then
    echo "Error: /persist is not mounted. Aborting bind mounts."
    exit 1
fi

{_generate_cleanup_bash_section(expanded_paths)}

# Mount persisting directories
{_generate_mount_commands(expanded_paths)}

# Lightweight ownership fix for directory entries only (non-recursive).
# The heavy recursive chown runs at build time instead.
chown {username}:{username} /home/{username}
for dir in "${{CURRENT_DIRS[@]}}"; do
    [[ "$dir" == /home/* ]] && chown {username}:{username} "$dir" 2>/dev/null || true
done

echo 'Persisting directories mounted and ownership verified.'
"""

    script_path = build_path("/usr/local/bin/mount-persisting-dirs.sh")
    write_file(script_path, script_content, mode=0o755)

import logging
import shlex

from util.shell import run_cmd, write_file, build_path, copy_project_file, BUILD_ROOT

logger = logging.getLogger(__name__)

# Moves a persisted home of an older layout to today's, at boot, before the cleanup
# below would delete what is no longer configured (config/setup/home_layout/home_layout.py)
HOME_LAYOUT = "/usr/local/lib/x86-64-setup/home-layout"

def c_mount_persisting_dirs(
    persisting_dirs: list[str],
    username: str,
    legacy_username: str | None = None,
    persisting_moved: dict[str, str] | None = None,
) -> None:
    """
    Phase 1 of persistence setup: Create directories and bind mount them.
    This runs BEFORE d_setup_os_core so pacman cache is available during pacstrap.

    persisting_moved: folders shown in the home elsewhere than they are kept
    (path -> its folder in /persist, "~" spelling), mounted after the others,
    in order. What they are kept in is never cleaned (CURRENT_DIRS): an image
    from before, which shows them at their own place, finds them there still.
    """
    moved = persisting_moved or {}
    _migrate_persistent_home(legacy_username, username)
    # The moved ones only at boot: nothing in the build writes there (Proton Drive's
    # folders), and a mount point made in them now would be synced as a new folder
    _mkdir_bind_persistence_dirs(persisting_dirs, username)
    copy_project_file("config/setup/home_layout/home_layout.py", build_path(HOME_LAYOUT), mode=0o755)
    _generate_persist_mount_script(persisting_dirs, username, moved)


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

if [[ -n "${{SKIP_CLEANUP:-}}" ]]; then
    echo "Not cleaning /persist: the home's layout could not be moved (see above)"
else
    echo "Cleaning unconfigured directories from /persist..."
    for item in /persist/*; do
        [[ -e "$item" ]] && cleanup_recursive "$item"
    done
fi"""


def _generate_mount_commands(expanded_paths: list[str], moved: list[tuple[str, str]] | None = None) -> str:
    """Generate the bash mount commands for each persisting directory, then each moved one
    ((path, the path it is kept at), mounted from /persist and that path)."""
    commands = []
    for expanded, kept in [(path, path) for path in expanded_paths] + list(moved or []):
        persist_path = f"/persist{kept}"
        commands.append(f'mkdir -p "{persist_path}" "{expanded}" && mount --bind "{persist_path}" "{expanded}"')
    return "\n".join(commands)


def _generate_persist_mount_script(
    persisting_dirs: list[str], username: str, moved: dict[str, str] | None = None
) -> None:
    """Generate the runtime script that mounts persisting directories after boot."""
    moved_paths = [(_expand_path(path, username), _expand_path(kept, username)) for path, kept in (moved or {}).items()]
    # What is cleaned is judged by where things are kept: a moved folder's own place
    expanded_paths = [_expand_path(dir_path, username) for dir_path in persisting_dirs]
    kept_paths = expanded_paths + [kept for _, kept in moved_paths]

    script_content = f"""#!/bin/bash
set -e

# Ensure persist partition is available
if ! mountpoint -q /persist; then
    echo "Error: /persist is not mounted. Aborting bind mounts."
    exit 1
fi

# The home's layout of before moves first: what it leaves is no longer configured,
# and the cleanup below would delete it. If it fails, nothing is cleaned.
SKIP_CLEANUP=
if [[ -d /persist/home/{username} ]]; then
    {HOME_LAYOUT} /persist/home/{username} || SKIP_CLEANUP=1
fi

{_generate_cleanup_bash_section(kept_paths)}

# Mount persisting directories
{_generate_mount_commands(expanded_paths, moved_paths)}

# Lightweight ownership fix for directory entries only (non-recursive).
# The heavy recursive chown runs at build time instead.
chown {username}:{username} /home/{username}
for dir in "${{CURRENT_DIRS[@]}}"{"".join(f' "{path}"' for path, _ in moved_paths)}; do
    [[ "$dir" == /home/* ]] && chown {username}:{username} "$dir" 2>/dev/null || true
done

echo 'Persisting directories mounted and ownership verified.'
"""

    script_path = build_path("/usr/local/bin/mount-persisting-dirs.sh")
    write_file(script_path, script_content, mode=0o755)

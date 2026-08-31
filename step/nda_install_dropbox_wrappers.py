from util.shell import build_path, write_file


def _install_dropbox_wrapper(
    username: str,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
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
    write_file_fn(build_path_fn("/usr/local/bin/dropbox"), wrapper, mode=0o755)


def _install_dropbox_browser_wrapper(
    username: str,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Open Dropbox sign-in URLs in the user's normal Brave profile."""
    wrapper = f'''#!/bin/sh
export HOME="/home/{username}"
export XDG_CONFIG_HOME="/home/{username}/.config"
export XDG_DATA_HOME="/home/{username}/.local/share"
exec /usr/local/bin/brave "$@"
'''
    write_file_fn(
        build_path_fn("/usr/local/bin/arch-setup-dropbox-browser"),
        wrapper,
        mode=0o755,
    )

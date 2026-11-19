#!/bin/bash
dropbox_home="/home/max/app/Dropbox"
if [ "$#" -eq 0 ] && [ -x "$dropbox_home/.dropbox-dist/dropboxd" ]; then
    dropbox_entry="$dropbox_home/.dropbox-dist/dropboxd"
else
    dropbox_entry="/usr/bin/dropbox"
fi

if ! command -v bwrap >/dev/null 2>&1; then
    echo "Dropbox requires bubblewrap to keep state out of /home/max" >&2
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
    --tmpfs "/home/max"
    --dir "/home/max/app"
    --bind "/home/max/app" "/home/max/app"
    --dir "/home/max/cloud"
    --bind "/home/max/cloud" "/home/max/cloud"
    --dir "/home/max/Downloads"
    --symlink "$dropbox_home/.dropbox" "/home/max/.dropbox"
    --symlink "$dropbox_home/.dropbox-dist" "/home/max/.dropbox-dist"
    --setenv HOME "$dropbox_home"
    --setenv XDG_CONFIG_HOME "$dropbox_home/.config"
    --setenv XDG_DATA_HOME "$dropbox_home/.local/share"
    --setenv XDG_CACHE_HOME "$dropbox_home/.cache"
    --setenv XDG_STATE_HOME "$dropbox_home/.local/state"
    --setenv XDG_CURRENT_DESKTOP X-Generic
    --setenv BROWSER /usr/local/bin/x86-64-setup-dropbox-browser
    --chdir "$dropbox_home"
    --die-with-parent
    --new-session
)
if [ -d "/home/max/Downloads" ]; then
    bwrap_args+=(
        --bind "/home/max/Downloads" "/home/max/Downloads"
    )
fi
if [ -d "/dev/dri" ]; then
    bwrap_args+=(
        --dev-bind "/dev/dri" "/dev/dri"
    )
fi

exec bwrap "${bwrap_args[@]}" -- "$dropbox_entry" "$@"

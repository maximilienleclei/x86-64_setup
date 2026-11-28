#!/bin/bash

set -euo pipefail

apollo_home="/home/max/app/Apollo"
apollo_config="$apollo_home/.config/sunshine"
apollo_bin="$apollo_home/bin"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Apollo requires an active desktop session." >&2
    exit 1
fi

if [ ! -S "$XDG_RUNTIME_DIR/bus" ]; then
    echo "Apollo requires the user's session D-Bus." >&2
    exit 1
fi

apollo_binary="$(readlink -f /usr/bin/apollo 2>/dev/null || true)"
if [ -z "$apollo_binary" ] || [ ! -x "$apollo_binary" ]; then
    echo "Apollo executable is not installed at /usr/bin/apollo." >&2
    exit 1
fi

if [ ! -x /usr/local/bin/x86-64-setup-steam ]; then
    echo "Apollo's Steam launcher is not installed at /usr/local/bin/x86-64-setup-steam." >&2
    exit 1
fi

if [ ! -x /usr/local/bin/x86-64-setup-apollo-open-url ]; then
    echo "Apollo's URL launcher is not installed at /usr/local/bin/x86-64-setup-apollo-open-url." >&2
    exit 1
fi

mkdir -p "$apollo_config" "$apollo_bin"

# KMS capture reads the compositor's DRM framebuffers. Bubblewrap's user
# namespace cannot provide the host-level CAP_SYS_ADMIN required for those DRM
# ioctls, so Apollo must execute directly in the host namespace. The packaged
# Apollo binary carries only cap_sys_admin+p and scopes it around KMS access.
export XDG_CONFIG_HOME="$apollo_home/.config"

# Keep Apollo's configured helper commands sandboxed even though Apollo itself
# must be host-native for KMS. These private aliases are found before /usr/bin.
ln -sfn /usr/local/bin/x86-64-setup-steam "$apollo_bin/steam"
ln -sfn /usr/local/bin/x86-64-setup-apollo-open-url "$apollo_bin/xdg-open"
export PATH="$apollo_bin:${PATH:-/usr/bin:/usr/local/bin}"

# KMS captures the complete Wayland desktop, including native Plasma windows.
# Later command-line options may still override this default when debugging an
# X11 session explicitly.
capture_args=(capture=kms)
if [ -n "${APOLLO_OUTPUT_NAME:-}" ]; then
    capture_args+=(output_name="$APOLLO_OUTPUT_NAME")
fi
exec "$apollo_binary" "${capture_args[@]}" "$@"

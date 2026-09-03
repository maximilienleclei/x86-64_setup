#!/bin/bash

set -euo pipefail

kdeconnect_home="/home/max/app/KDEConnect"
mkdir -p \
    "$kdeconnect_home/.config" \
    "$kdeconnect_home/.local/share" \
    "$kdeconnect_home/.local/state" \
    "$kdeconnect_home/.cache"

# KDE Connect's daemon is D-Bus and LAN native, so it is not wrapped in the
# GUI's Bubblewrap process namespace. Its persistent state is still isolated
# to the application's home through the XDG variables below.
exec env \
    HOME="$kdeconnect_home" \
    XDG_CONFIG_HOME="$kdeconnect_home/.config" \
    XDG_DATA_HOME="$kdeconnect_home/.local/share" \
    XDG_STATE_HOME="$kdeconnect_home/.local/state" \
    XDG_CACHE_HOME="$kdeconnect_home/.cache" \
    /usr/bin/kdeconnectd "$@"

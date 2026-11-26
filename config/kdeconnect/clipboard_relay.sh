#!/bin/bash
# Run by `wl-paste --watch` on every change of the desktop clipboard, with the
# new text on stdin. KDE Connect only sends a copy made on this machine; text
# that arrived from one device stays here. Sending the clipboard to every
# paired device makes the desktop a hub: copy on any device, paste on all.
# Text equal to the last one relayed is skipped, so a device that sends it
# back does not start a loop.
set -euo pipefail

text=$(cat)
[ -n "$text" ] || exit 0

state="${XDG_RUNTIME_DIR:?}/x86-64-setup-clipboard-relay"
sum=$(printf '%s' "$text" | sha256sum | cut -d' ' -f1)
if [ -f "$state" ] && [ "$(cat "$state")" = "$sum" ]; then
    exit 0
fi
printf '%s\n' "$sum" > "$state"

# Paired and reachable devices only.
kdeconnect-cli --list-available --id-only 2>/dev/null | while read -r id; do
    busctl --user call org.kde.kdeconnect \
        "/modules/kdeconnect/devices/$id/clipboard" \
        org.kde.kdeconnect.device.clipboard sendClipboard >/dev/null 2>&1 || true
done

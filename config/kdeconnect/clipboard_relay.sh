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

# When it was sent, for the Pixel's Clip Send (x86-64-setup-clipboard-receive,
# GET /recent): KDE Connect writing it on the phone is a copy there too, which
# it must not send back.
date +%s%3N > "$state.sent"

# Paired and reachable devices only.
kdeconnect-cli --list-available --id-only 2>/dev/null | while read -r id; do
    busctl --user call org.kde.kdeconnect \
        "/modules/kdeconnect/devices/$id/clipboard" \
        org.kde.kdeconnect.device.clipboard sendClipboard >/dev/null 2>&1 || true
done

# Ten minutes later, if nothing newer was copied, replace it with a single space,
# so a copy (a password) does not linger anywhere: this script runs again for
# the space and sends it to every device, like any copy. An empty clipboard
# would not do: it is not sent (see the top), so the devices would keep the
# text. The space itself is not replaced again.
[ "$text" != " " ] || exit 0
# shellcheck disable=SC2016  # expanded by the inner bash, from its arguments
setsid bash -c '
    sleep "$1"
    if [ "$(cat "$2" 2>/dev/null)" = "$3" ] &&
       [ "$(printf "%s" "$(wl-paste --type text 2>/dev/null)" | sha256sum | cut -d" " -f1)" = "$3" ]; then
        printf " " | wl-copy
    fi
' clear "${CLIPBOARD_CLEAR_AFTER:-600}" "$state" "$sum" </dev/null >/dev/null 2>&1 &

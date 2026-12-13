#!/bin/bash
# Show and control another machine's main screen (its KRDP server, which
# streams that one alone), whatever its resolution, scaled into a 1280x720
# window. Signed in with
# the password the machines share: no login to type.
# Usage: x86-64-setup-remote-screen <host>
#
# FreeRDP's SDL client: a Wayland window, so 1280x720 are real pixels on a
# scaled screen (the X11 client was scaled up by KWin and kept growing to the
# remote screen's size), and the remote desktop is scaled into it. Nothing is
# kept between connections (KRDC asked for the password from the second one
# on), and the arguments, the password with them, come on stdin, so the
# password is not in the process list. The certificate is trusted on first
# use (~/.config/freerdp, persisted).
set -euo pipefail

host=${1:?usage: x86-64-setup-remote-screen <host>}
password=$(cat /etc/x86-64-setup/krdp_password)

# Its screens on first (config/app/KRdp/wake_screens.sh): waking them during
# the connection ends it. Not reachable over SSH: connect all the same.
ssh -o BatchMode=yes -o ConnectTimeout=5 "$host" x86-64-setup-wake-screens \
    </dev/null >/dev/null 2>&1 || true

# The tailnet name (MagicDNS): the servers listen on the tailnet only.
exec sdl-freerdp3 /args-from:stdin < <(printf '%s\n' \
    "/v:$host" "/u:$USER" "/p:$password" \
    /size:1280x720 /cert:tofu "/title:Remote control $host")

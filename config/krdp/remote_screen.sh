#!/bin/bash
# Show and control another machine's screen (its KRDP server), at 1280x720,
# signed in with the password the machines share: no login to type.
# Usage: x86-64-setup-remote-screen <host>
#
# FreeRDP's own client: nothing is kept between connections (KRDC asked for
# the password from the second one on), and the arguments, the password with
# them, come on stdin, so the password is not in the process list. A fixed
# 720p also keeps the stream light for the slower machines to encode.
# The certificate is trusted on first use (~/.config/freerdp, persisted).
set -euo pipefail

host=${1:?usage: x86-64-setup-remote-screen <host>}
password=$(cat /etc/x86-64-setup/krdp_password)

# The tailnet name (MagicDNS): the servers listen on the tailnet only.
exec xfreerdp3 /args-from:stdin < <(printf '%s\n' \
    "/v:$host" "/u:$USER" "/p:$password" \
    /size:1280x720 /cert:tofu +clipboard "/title:Remote screen - $host")

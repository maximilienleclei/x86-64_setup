#!/bin/bash
# Show and control another machine's screen in KRDC (its KRDP server), signed
# in with the password the machines share: no login to type.
# Usage: x86-64-setup-remote-screen <host>
set -euo pipefail

host=${1:?usage: x86-64-setup-remote-screen <host>}
password=$(cat /etc/x86-64-setup/krdp_password)

# The tailnet name (MagicDNS): the servers listen on the tailnet only.
exec /usr/bin/krdc "rdp://$USER:$password@$host"

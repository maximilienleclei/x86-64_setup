#!/bin/bash

set -euo pipefail

# FortiClient's bundled tray is a legacy GTK2/X11 app.  Start it from the
# GUI launcher so it inherits the active Plasma display and DBus session, but
# do not start either component during login.
if ! pgrep -u "$(id -u)" -x fortitray >/dev/null 2>&1; then
    setsid /opt/forticlient/fortitray >/dev/null 2>&1 &
fi

exec /opt/forticlient/gui/FortiClient "$@"

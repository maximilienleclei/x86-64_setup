#!/bin/bash

set -euo pipefail

# bubblewrap intentionally disables setuid and privilege escalation inside the
# sandbox.  FortiClient's Linux tray nevertheless hard-codes pkexec for its
# shutdown and unlock actions.  Run the real host pkexec from a transient user
# systemd unit so it is outside the sandbox while retaining the normal polkit
# prompt and authorization flow.
run_environment=()
for variable in DISPLAY WAYLAND_DISPLAY XAUTHORITY; do
    if [ -n "${!variable:-}" ]; then
        run_environment+=("--setenv=${variable}=${!variable}")
    fi
done

shutdown_command=false
if [ "$#" -eq 2 ] \
    && [ "$1" = "/bin/bash" ] \
    && [ "$2" = "/opt/forticlient/stop-forticlient.sh" ]; then
    shutdown_command=true
fi

/usr/bin/systemd-run \
    --user \
    --quiet \
    --collect \
    --pipe \
    --wait \
    "${run_environment[@]}" \
    -- \
    /usr/bin/pkexec "$@"

# The vendor command above stops the privileged scheduler, but its following
# killall cannot cross bubblewrap's PID namespace.  Stop the transient user
# app unit as well, which removes both the tray and GUI processes cleanly.
if [ "$shutdown_command" = true ]; then
    /usr/bin/systemctl --user --no-block stop 'app-forticlient@*.service' >/dev/null 2>&1 || true
fi

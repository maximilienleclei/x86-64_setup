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

# The GUI probes the scheduler with `ps` before it starts.  The sandbox has a
# private PID namespace, so that probe cannot see the host scheduler and would
# otherwise trigger an unnecessary polkit prompt on every launch.  Query the
# service through the host system bus instead and return the marker expected by
# the GUI when it is already running.  If it is actually stopped, fall through
# to the real host pkexec below so FortiClient can start it normally.
scheduler_start_command=false
if [ "$#" -eq 4 ] \
    && [ "$1" = "--disable-internal-agent" ] \
    && [ "$2" = "/bin/bash" ] \
    && [ "$3" = "-c" ] \
    && [[ "$4" == *"systemctl start forticlient"* ]]; then
    scheduler_start_command=true
fi

if [ "$scheduler_start_command" = true ] \
    && [[ "$(
        /usr/bin/busctl --system --no-pager get-property \
            org.freedesktop.systemd1 \
            /org/freedesktop/systemd1/unit/forticlient_2eservice \
            org.freedesktop.systemd1.Unit ActiveState 2>/dev/null
    )" = 's "active"' ]]; then
    printf 'SUDOPROMPT\n'
    exit 0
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
# killall cannot cross bubblewrap's PID namespace.  Defer stopping the user app
# unit until this helper has returned: FortiTray calls pkexec synchronously and
# stopping its own cgroup from inside that callback can crash the tray.
if [ "$shutdown_command" = true ]; then
    /usr/bin/systemd-run \
        --user \
        --quiet \
        --collect \
        --service-type=exec \
        /usr/bin/bash \
        -c '/usr/bin/sleep 1; /usr/bin/systemctl --user stop "app-forticlient@*.service"' \
        >/dev/null 2>&1 || true
fi

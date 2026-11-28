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
shutdown_marker=/home/max/.forticlient-shutdown-requested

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

# FortiTray waits synchronously for pkexec from its Quit callback.  Stopping
# forticlient.service before pkexec returns tears down the scheduler's IPC
# while the tray is still running and causes FortiTray 7.4.3 to segfault.  For
# the vendor shutdown action, authorize a delayed systemd stop instead; the
# tray is terminated before the callback can return.  Other vendor actions
# still run through pkexec unchanged.
if [ "$shutdown_command" = true ]; then
    # Set this before waiting for polkit.  The tray supervisor must not
    # mistake the vendor tray's intentional exit for a crash and restart it.
    : > "$shutdown_marker"
    if ! /usr/bin/systemd-run \
        --user \
        --quiet \
        --collect \
        --pipe \
        --wait \
        "${run_environment[@]}" \
        -- \
        /usr/bin/pkexec \
        /usr/bin/systemd-run \
        --system \
        --quiet \
        --collect \
        --on-active=3s \
        /usr/bin/systemctl stop forticlient; then
        rm -f "$shutdown_marker"
        exit 1
    fi
else
    /usr/bin/systemd-run \
        --user \
        --quiet \
        --collect \
        --pipe \
        --wait \
        "${run_environment[@]}" \
        -- \
        /usr/bin/pkexec "$@"
fi

# The vendor shutdown path also needs to stop the user app unit because its
# following killall cannot cross bubblewrap's PID namespace.  Request that
# stop before allowing the vendor callback to continue, then terminate the
# tray itself.  FortiTray's Quit callback is not safe to return through on
# version 7.4.3: it crashes in a worker thread immediately after pkexec.
if [ "$shutdown_command" = true ]; then
    /usr/bin/systemd-run \
        --user \
        --quiet \
        --collect \
        --no-block \
        --service-type=exec \
        /usr/bin/systemctl \
        --user \
        stop \
        "app-forticlient@*.service" \
        >/dev/null 2>&1 || true
    /usr/bin/killall fortitray >/dev/null 2>&1 || true
    exit 1
fi

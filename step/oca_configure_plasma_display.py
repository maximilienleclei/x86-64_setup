from util.shell import HostName, build_path, write_file


def _setup_plasma_display_order(
    hostname: HostName,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Install the display-readiness gate used before Plasma starts."""
    target_output = "DP-1" if hostname == "desktop" else ""
    display_ready_script = r'''#!/bin/bash
set -u

readonly target_output="@TARGET_OUTPUT@"
export ARCH_SETUP_PANEL_TARGET="$target_output"

load_display_environment() {
    local runtime_dir socket_path
    runtime_dir="${XDG_RUNTIME_DIR:-/run/user/$(/usr/bin/id -u)}"
    for socket_path in "$runtime_dir"/wayland-*; do
        if [[ -S "$socket_path" ]]; then
            export XDG_RUNTIME_DIR="$runtime_dir"
            export WAYLAND_DISPLAY="${socket_path##*/}"
            export XDG_SESSION_TYPE=wayland
            export QT_QPA_PLATFORM=wayland
            if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" && -S "$runtime_dir/bus" ]]; then
                export DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime_dir/bus"
            fi
            return 0
        fi
    done
    return 1
}

topology_signature() {
    /usr/bin/kscreen-doctor --json 2>/dev/null |
        /usr/bin/python -c '
import json
import os
import sys

try:
    data = json.load(sys.stdin)
except (json.JSONDecodeError, OSError):
    raise SystemExit(1)

active = []
for output in data.get("outputs", []):
    if not output.get("connected") or not output.get("enabled"):
        continue
    position = output.get("pos") or {}
    try:
        x = int(position["x"])
        y = int(position["y"])
        output_id = int(output.get("id", 0))
    except (KeyError, TypeError, ValueError):
        continue
    active.append((x, y, output_id, str(output.get("name", ""))))

if not active:
    raise SystemExit(1)

active.sort(key=lambda item: (item[0], item[1], item[2]))
positions = []
for x, y, _, _ in active:
    if (x, y) not in positions:
        positions.append((x, y))

target = os.environ.get("ARCH_SETUP_PANEL_TARGET", "")
target_present = not target or any(name == target for *_, name in active)
signature = ";".join(f"{x},{y}" for x, y in positions)
print(("yes" if target_present else "no") + "|" + signature)
'
}

topology_signature=""
stable_samples=0
primary_configured=no
for attempt in {1..20}; do
    state=""
    if load_display_environment; then
        if [[ -n "$target_output" && "$primary_configured" == no ]]; then
            if /usr/bin/kscreen-doctor "output.$target_output.priority.1" >/dev/null 2>&1; then
                primary_configured=yes
            fi
        fi
        state="$(topology_signature || true)"
    fi
    if [[ "$state" == *"|"* ]]; then
        target_present="${state%%|*}"
        current_signature="${state#*|}"
        if [[ "$current_signature" == "$topology_signature" ]]; then
            stable_samples=$((stable_samples + 1))
        else
            stable_samples=1
            topology_signature="$current_signature"
        fi

        if [[ "$stable_samples" -ge 3 ]] && {
            [[ "$target_present" == "yes" ]] || [[ "$attempt" -ge 20 ]]
        }; then
            echo "Plasma display topology ready: $current_signature"
            exit 0
        fi
    fi
    sleep 0.5
done

# Do not block login indefinitely if a monitor is disconnected or a driver is
# slow. The post-session panel repair remains available as a fallback.
echo "Plasma display topology did not settle before shell startup; continuing" >&2
exit 0
'''.replace("@TARGET_OUTPUT@", target_output)
    write_file_fn(
        build_path_fn("/usr/local/bin/arch-setup-plasma-display-ready"),
        display_ready_script,
        mode=0o755,
    )

    kscreen_dropin = """[Unit]
After=plasma-kwin_wayland.service
"""
    write_file_fn(
        build_path_fn(
            "/etc/systemd/user/plasma-kscreen.service.d/"
            "arch-setup-display-order.conf"
        ),
        kscreen_dropin,
    )

    plasmashell_dropin = """[Unit]
After=plasma-kwin_wayland.service plasma-kscreen.service
Wants=plasma-kwin_wayland.service plasma-kscreen.service

[Service]
ExecStartPre=/usr/local/bin/arch-setup-plasma-display-ready
"""
    write_file_fn(
        build_path_fn(
            "/etc/systemd/user/plasma-plasmashell.service.d/"
            "arch-setup-display-order.conf"
        ),
        plasmashell_dropin,
    )

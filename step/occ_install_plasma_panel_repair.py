from step.ocb_generate_plasma_panel_scripts import (
    PANEL_HEALTH_SCRIPT,
    PANEL_SETUP_SCRIPT,
)
from util.shell import HostName, build_path, write_file


def _install_plasma_panel_repair(
    hostname: HostName,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Install the runtime script that repairs the Plasma taskbar panel."""
    target_output = "DP-1" if hostname == "desktop" else ""
    repair_script = r'''#!/bin/bash
set -u

readonly target_output="@TARGET_OUTPUT@"
export ARCH_SETUP_PANEL_TARGET="$target_output"

topology_state() {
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
target_position = None
if target:
    for x, y, _, name in active:
        if name == target:
            target_position = (x, y)
            break

if target:
    target_index = positions.index(target_position) if target_position else -1
else:
    target_index = 0

signature = ";".join(f"{x},{y}" for x, y in positions)
print(f"{target_index}|{signature}")
'
}

topology_signature=""
stable_samples=0
target_screen=""

# KScreen can expose one output before the rest of the layout is ready. Wait
# for a stable topology so the panel is not assigned using an early screen
# number. If the preferred output never appears, use the first valid screen.
for attempt in {1..60}; do
    state="$(topology_state || true)"
    if [[ "$state" == *"|"* ]]; then
        candidate="${state%%|*}"
        current_signature="${state#*|}"
        if [[ "$current_signature" == "$topology_signature" ]]; then
            stable_samples=$((stable_samples + 1))
        else
            stable_samples=1
            topology_signature="$current_signature"
        fi

        if [[ "$stable_samples" -ge 3 ]] && {
            [[ "$candidate" =~ ^[0-9]+$ ]] || [[ "$attempt" -ge 60 ]]
        }; then
            if [[ "$candidate" =~ ^[0-9]+$ ]]; then
                target_screen="$candidate"
            else
                target_screen=0
            fi
            break
        fi
    fi
    sleep 1
done

if [[ -z "$target_screen" ]]; then
    echo "Could not determine an active Plasma screen" >&2
    exit 1
fi

read -r -d '' plasma_script <<PLASMA_SCRIPT || true
@PANEL_SETUP_SCRIPT@
PLASMA_SCRIPT

read -r -d '' panel_health_script <<PANEL_HEALTH_SCRIPT || true
@PANEL_HEALTH_SCRIPT@
PANEL_HEALTH_SCRIPT

panel_health() {
    /usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
        org.kde.PlasmaShell.evaluateScript "$panel_health_script" \
        2>/dev/null || true
}

panel_state=""
for attempt in {1..30}; do
    if /usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
        org.kde.PlasmaShell.evaluateScript "$plasma_script" >/dev/null 2>&1; then
        panel_state="$(panel_health)"
        if [[ "$panel_state" == "healthy" ]]; then
            echo "Plasma panel ready on screen $target_screen"
            exit 0
        fi
        break
    fi
    sleep 1
done

if [[ "$panel_state" != "healthy" ]]; then
    # A panel can survive the first shell start with screen=-1 and a collapsed
    # view. Changing its properties does not recreate that view; restarting
    # the shell after KScreen is stable does. Do this only for the unhealthy
    # case so normal logins do not get a needless shell restart.
    if ! /usr/bin/systemctl --user restart plasma-plasmashell.service; then
        /usr/bin/systemctl --user start plasma-plasmashell.service
    fi

    for attempt in {1..30}; do
        panel_state="$(panel_health)"
        if [[ "$panel_state" == "healthy" ]]; then
            echo "Plasma panel recovered on screen $target_screen"
            exit 0
        fi
        sleep 1
    done
fi

echo "Could not repair the Plasma panel" >&2
exit 1
'''.replace("@TARGET_OUTPUT@", target_output)
    repair_script = repair_script.replace("@PANEL_SETUP_SCRIPT@", PANEL_SETUP_SCRIPT)
    repair_script = repair_script.replace("@PANEL_HEALTH_SCRIPT@", PANEL_HEALTH_SCRIPT)
    write_file_fn(
        build_path_fn("/usr/local/bin/arch-setup-plasma-panel"),
        repair_script,
        mode=0o755,
    )

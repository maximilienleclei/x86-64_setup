from util.shell import write_file, build_path, HostName

def _setup_plasma_panel_repair(hostname: HostName) -> None:
    """Repair the Plasma taskbar after the session and outputs are ready."""
    # The desktop's managed layout uses the AOC as its primary display.  The
    # connector name is stable; the Plasma screen number is not, so the
    # runtime script derives the number from the active KScreen positions.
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
for attempt in {1..20}; do
    state=""
    if load_display_environment; then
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
    write_file(
        build_path("/usr/local/bin/arch-setup-plasma-display-ready"),
        display_ready_script,
        mode=0o755,
    )

    kscreen_dropin = """[Unit]
After=plasma-kwin_wayland.service
"""
    write_file(
        build_path(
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
    write_file(
        build_path(
            "/etc/systemd/user/plasma-plasmashell.service.d/"
            "arch-setup-display-order.conf"
        ),
        plasmashell_dropin,
    )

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

# KScreen can expose one output before the rest of the layout is ready.  Wait
# for a stable topology so the panel is not assigned using an early screen
# number.  If the preferred output never appears, use the first valid screen.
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
const requestedScreen = ${target_screen};
const targetScreen = Math.min(
    Math.max(requestedScreen, 0),
    Math.max(screenCount - 1, 0)
);

function findWidget(panel, type) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (widget && widget.type === type) {
            return widget;
        }
    }
    return null;
}

let panel = null;
for (const candidate of panels()) {
    if (findWidget(candidate, "org.kde.plasma.icontasks")) {
        panel = candidate;
        break;
    }
}

let created = false;
if (!panel) {
    const existingPanels = panels();
    if (existingPanels.length > 0) {
        panel = existingPanels[0];
    } else {
        panel = new Panel;
        created = true;
    }
}

panel.screen = targetScreen;
panel.location = "bottom";
panel.floating = false;
if (!panel.height || panel.height < 1) {
    panel.height = 46;
}

if (created) {
    let launcher = panel.addWidget("org.prosume.plasma.kickoffflat");
    if (!launcher) {
        launcher = panel.addWidget("org.kde.plasma.kickoff");
    }
    panel.addWidget("org.kde.plasma.pager");
    panel.addWidget("org.kde.plasma.icontasks");
    panel.addWidget("org.kde.plasma.marginsseparator");
    panel.addWidget("org.kde.plasma.systemtray");
    panel.addWidget("org.kde.plasma.digitalclock");
} else if (!findWidget(panel, "org.kde.plasma.icontasks")) {
    panel.addWidget("org.kde.plasma.icontasks");
}

panel.reloadConfig();
PLASMA_SCRIPT

read -r -d '' panel_health_script <<PANEL_HEALTH_SCRIPT || true
const requestedScreen = ${target_screen};
const targetScreen = Math.min(
    Math.max(requestedScreen, 0),
    Math.max(screenCount - 1, 0)
);

function hasWidget(panel, type) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (widget && widget.type === type) {
            return true;
        }
    }
    return false;
}

let healthy = false;
for (const panel of panels()) {
    if (
        panel.screen === targetScreen &&
        panel.location === "bottom" &&
        !panel.floating &&
        panel.length >= 100 &&
        hasWidget(panel, "org.kde.plasma.icontasks")
    ) {
        healthy = true;
        break;
    }
}

print(healthy ? "healthy" : "repair");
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
    # view.  Changing its properties does not recreate that view; restarting
    # the shell after KScreen is stable does.  Do this only for the unhealthy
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
    write_file(
        build_path("/usr/local/bin/arch-setup-plasma-panel"),
        repair_script,
        mode=0o755,
    )

    service_content = """[Unit]
Description=Ensure the Plasma taskbar panel is available
After=graphical-session.target plasma-kscreen.service plasma-plasmashell.service
Wants=plasma-kscreen.service plasma-plasmashell.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/arch-setup-plasma-panel
RemainAfterExit=yes
Restart=on-failure
RestartSec=5
TimeoutStartSec=150

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/arch-setup-plasma-panel.service"
    )
    write_file(service_path, service_content)

    wants_dir = build_path("/etc/systemd/user/graphical-session.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "arch-setup-plasma-panel.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../arch-setup-plasma-panel.service")

    # Older images started this service from default.target, before the
    # graphical session had imported DISPLAY/WAYLAND_DISPLAY.  Remove that
    # early-start link when updating an existing installation.
    legacy_symlink_path = build_path(
        "/etc/systemd/user/default.target.wants/arch-setup-plasma-panel.service"
    )
    if legacy_symlink_path.exists() or legacy_symlink_path.is_symlink():
        legacy_symlink_path.unlink()

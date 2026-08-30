import os
import subprocess
from pathlib import Path

from util.misc import get_partition
from util.shell import chroot, write_file, build_path, user_home, HostName


def o_configure_session(
    username: str,
    hostname: HostName,
    main_disk: str,
    main_partition_name: str | None,
    show_nextcloud: bool,
    default_session: str,
) -> None:
    """Configure session settings (KDE, gamescope, SDDM)."""
    _setup_kde_settings(username, hostname)
    _setup_dolphin_places(
        username,
        main_disk,
        main_partition_name,
        show_nextcloud,
    )
    _setup_gamemode_sessions(hostname, username)
    _setup_sddm_default_session(username, default_session)
    _setup_sddm_autologin(username, default_session)
    _setup_aoc_brightness(hostname)
    if hostname == "deck":
        _setup_virtual_keyboard(username)


def _setup_sddm_default_session(username: str, default_session: str) -> None:
    """Configure SDDM default session via state file.

    SDDM uses /var/lib/sddm/state.conf to remember the last selected session.
    On an immutable system where this file gets wiped on boot, we bake the
    desired default into the golden image.
    """
    state_content = f"""[Last]
User={username}
Session={default_session}
"""
    state_path = build_path("/var/lib/sddm/state.conf")
    write_file(state_path, state_content)


def _setup_sddm_autologin(username: str, default_session: str) -> None:
    """Start the configured user's desktop immediately after boot unlock."""
    autologin_content = f"""[Autologin]
User={username}
Session={Path(default_session).name}
"""
    sddm_dir = build_path("/etc/sddm.conf.d")
    sddm_dir.mkdir(parents=True, exist_ok=True)
    write_file(sddm_dir / "autologin.conf", autologin_content)


def _setup_virtual_keyboard(username: str) -> None:
    """Configure virtual keyboard for SDDM and KDE Plasma (Steam Deck)."""
    # SDDM: enable Qt Virtual Keyboard for login/lock screen
    sddm_conf = """[General]
InputMethod=qtvirtualkeyboard
"""
    sddm_dir = build_path("/etc/sddm.conf.d")
    sddm_dir.mkdir(parents=True, exist_ok=True)
    write_file(sddm_dir / "virtualkeyboard.conf", sddm_conf)

    # KDE Plasma: enable Maliit virtual keyboard
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key VirtualKeyboardEnabled true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group Wayland --key InputMethod /usr/share/applications/com.github.nickvergessen.maliit-keyboard.desktop")


def _setup_aoc_brightness(hostname: HostName) -> None:
    """Apply the AOC's 50 percent KDE brightness at every desktop login."""
    if hostname != "desktop":
        return

    brightness_script = r'''#!/bin/bash
set -u

readonly powerdevil_service="org.kde.Solid.PowerManagement"
readonly brightness_root="/org/kde/ScreenBrightness"
readonly target_label="Q27G3XMN"
readonly target_brightness=5000

find_target_display() {
    local display_number label
    for display_number in {0..15}; do
        label="$(/usr/bin/qdbus6 "$powerdevil_service" \
            "$brightness_root/display$display_number" \
            org.kde.ScreenBrightness.Display.Label 2>/dev/null || true)"
        if [[ "$label" == "$target_label" ]]; then
            printf '%s\n' "$display_number"
            return 0
        fi
    done
    return 1
}

for attempt in {1..30}; do
    display_number="$(find_target_display || true)"
    if [[ -n "$display_number" ]]; then
        display_path="$brightness_root/display$display_number"
        if /usr/bin/qdbus6 "$powerdevil_service" "$display_path" \
            org.kde.ScreenBrightness.Display.SetBrightness \
            "$target_brightness" 0; then
            # PowerDevil can finish probing DDC/CI just after its D-Bus object
            # appears. Confirm the value after a short settling period so a
            # late probe cannot immediately restore 100 percent.
            sleep 1
            current_brightness="$(/usr/bin/qdbus6 "$powerdevil_service" \
                "$display_path" \
                org.kde.ScreenBrightness.Display.Brightness \
                2>/dev/null || true)"
            if [[ "$current_brightness" == "$target_brightness" ]]; then
                exit 0
            fi
        fi
    fi
    sleep 2
done

echo "Could not set $target_label brightness to 50 percent" >&2
exit 1
'''
    write_file(
        build_path("/usr/local/bin/arch-setup-aoc-brightness"),
        brightness_script,
        mode=0o755,
    )

    service_content = """[Unit]
Description=Set AOC monitor brightness to 50 percent
After=plasma-powerdevil.service
Wants=plasma-powerdevil.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/arch-setup-aoc-brightness
RemainAfterExit=yes
Restart=on-failure
RestartSec=10
TimeoutStartSec=90

[Install]
WantedBy=default.target
"""
    service_path = build_path(
        "/etc/systemd/user/arch-setup-aoc-brightness.service"
    )
    write_file(service_path, service_content)

    wants_dir = build_path("/etc/systemd/user/default.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "arch-setup-aoc-brightness.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../arch-setup-aoc-brightness.service")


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


def _setup_weather_widget_repair(hostname: HostName) -> None:
    """Configure the weather applet after Plasma has created its tray child."""
    weather_script = r'''#!/bin/bash
set -u

read -r -d '' plasma_script <<'PLASMA_SCRIPT' || true
const weatherWidget = "org.kde.plasma.weather";
const weatherProvider = "envcan";
const weatherPlaceDisplayName = "Toronto, ON";
const weatherPlaceInfo = "ON|s0000458";

function configureWeatherApplet(appletConfig) {
    const configuration = ConfigFile(appletConfig, "Configuration");
    const appearance = ConfigFile(configuration, "Appearance");
    appearance.writeEntry("showTemperatureInCompactMode", true);
    appearance.writeEntry("showTemperatureInBadge", true);

    const weatherStation = ConfigFile(configuration, "WeatherStation");
    weatherStation.writeEntry("placeDisplayName", weatherPlaceDisplayName);
    weatherStation.writeEntry("placeInfo", weatherPlaceInfo);
    weatherStation.writeEntry("provider", weatherProvider);
}

function configureWeatherChildren(panel, systemTray) {
    const plasmaConfig = ConfigFile(
        "plasma-org.kde.plasma.desktop-appletsrc", "Containments"
    );
    const panelConfig = ConfigFile(plasmaConfig, String(panel.id));
    const appletsConfig = ConfigFile(panelConfig, "Applets");
    const systemTrayConfig = ConfigFile(appletsConfig, String(systemTray.id));
    const childAppletsConfig = ConfigFile(systemTrayConfig, "Applets");
    let configured = false;

    for (const childId of childAppletsConfig.groupList) {
        const childConfig = ConfigFile(childAppletsConfig, String(childId));
        if (childConfig.readEntry("plugin", "") === weatherWidget) {
            configureWeatherApplet(childConfig);
            configured = true;
        }
    }
    return configured;
}

function updateWeatherTrayVisibility(systemTray) {
    systemTray.currentConfigGroup = ["General"];
    const existingExtra = systemTray.readConfig("extraItems", "");
    const extraItems = existingExtra ? existingExtra.split(",") : [];
    const existingHidden = systemTray.readConfig("hiddenItems", "");
    const hiddenItems = existingHidden ? existingHidden.split(",") : [];
    const existingShown = systemTray.readConfig("shownItems", "");
    const shownItems = existingShown ? existingShown.split(",") : [];
    let changed = false;

    if (extraItems.indexOf(weatherWidget) === -1) {
        extraItems.push(weatherWidget);
        systemTray.writeConfig("extraItems", extraItems.join(","));
        changed = true;
    }

    const hiddenIndex = hiddenItems.indexOf(weatherWidget);
    if (hiddenIndex !== -1) {
        hiddenItems.splice(hiddenIndex, 1);
        systemTray.writeConfig("hiddenItems", hiddenItems.join(","));
        changed = true;
    }

    if (shownItems.indexOf(weatherWidget) === -1) {
        shownItems.push(weatherWidget);
        systemTray.writeConfig("shownItems", shownItems.join(","));
        changed = true;
    }

    return changed;
}

let configured = false;
for (const panel of panels()) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (!widget || widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        // Reload on every retry: the tray creates its child applets
        // asynchronously, after the first migration has already run.
        updateWeatherTrayVisibility(widget);
        widget.reloadConfig();
        if (configureWeatherChildren(panel, widget)) {
            widget.reloadConfig();
            configured = true;
        }
    }
}

print(configured ? "configured" : "waiting");
PLASMA_SCRIPT

for attempt in {1..90}; do
    state="$(/usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
        org.kde.PlasmaShell.evaluateScript "$plasma_script" \
        2>/dev/null || true)"
    if [[ "$state" == *"configured"* ]]; then
        echo "Toronto weather widget configured"
        exit 0
    fi
    sleep 1
done

echo "Could not configure the Toronto weather widget" >&2
exit 1
'''
    write_file(
        build_path("/usr/local/bin/arch-setup-weather-widget"),
        weather_script,
        mode=0o755,
    )

    service_content = """[Unit]
Description=Configure the Plasma weather widget
After=plasma-plasmashell.service arch-setup-plasma-panel.service
Wants=plasma-plasmashell.service arch-setup-plasma-panel.service
PartOf=graphical-session.target

[Service]
Type=oneshot
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus
ExecStart=/usr/local/bin/arch-setup-weather-widget
RemainAfterExit=yes
Restart=on-failure
RestartSec=5
TimeoutStartSec=100

[Install]
WantedBy=graphical-session.target
"""
    service_path = build_path(
        "/etc/systemd/user/arch-setup-weather-widget.service"
    )
    write_file(service_path, service_content)

    wants_dir = build_path("/etc/systemd/user/graphical-session.target.wants")
    wants_dir.mkdir(parents=True, exist_ok=True)
    symlink_path = wants_dir / "arch-setup-weather-widget.service"
    if symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink()
    symlink_path.symlink_to("../arch-setup-weather-widget.service")

    # Remove a possible early-start link from an intermediate image version.
    legacy_symlink_path = build_path(
        "/etc/systemd/user/default.target.wants/arch-setup-weather-widget.service"
    )
    if legacy_symlink_path.exists() or legacy_symlink_path.is_symlink():
        legacy_symlink_path.unlink()


def _setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings."""
    _setup_plasma_panel_repair(hostname)
    _setup_weather_widget_repair(hostname)

    # Always show hidden files in Dolphin.
    chroot(f"sudo -u {username} kwriteconfig6 --file dolphinrc --group General --key ShowHiddenFiles true")

    # Numpad accented characters (XKB variant set in l_configure_hardware)
    chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key LayoutList us")
    chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key VariantList numpad_accents")
    chroot(f"sudo -u {username} kwriteconfig6 --file kxkbrc --group Layout --key Use true")

    # Dark mode
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group KDE --key LookAndFeelPackage org.kde.breezedark.desktop")
    chroot(f"sudo -u {username} kwriteconfig6 --file kdeglobals --group General --key ColorScheme BreezeDark")

    _disable_idle_screen_lock(username)

    # Disable idle auto-suspend. Configure laptop lid close as suspend;
    # PowerDevil may otherwise inhibit logind while the session is running.
    for profile in ["AC", "Battery", "LowBattery"]:
        chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key AutoSuspendAction 0")
        if hostname in ("macbook", "legion"):
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key LidAction 1")
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key SleepMode 1")
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key InhibitLidActionWhenExternalMonitorPresent false")
        else:
            chroot(f"sudo -u {username} kwriteconfig6 --file powerdevilrc --group {profile} --group SuspendAndShutdown --key LidAction 8")

    # Night Color (blue light filter, 2500K from 6pm to 7am)
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Active true")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key Mode Times")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key NightTemperature 2500")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key EveningBeginFixed 1800")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group NightColor --key MorningBeginFixed 0700")

    # Disable sticky edges between monitors
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier --key EdgeBarrier 0")
    chroot(f"sudo -u {username} kwriteconfig6 --file kwinrc --group EdgeBarrier --key CornerBarrier false")

    # Disable KDE Welcome Center on first login
    chroot(f"sudo -u {username} kwriteconfig6 --file plasma-welcomerc --group General --key LastSeenVersion 999.0.0")

    # Wallpaper: Bing Picture of the Day on all screens
    # Uses a Plasma desktop script that runs once on first login
    potd_script = """\
var allDesktops = desktops();
for (var i = 0; i < allDesktops.length; i++) {
    var d = allDesktops[i];
    d.wallpaperPlugin = "org.kde.potd";
    d.currentConfigGroup = ["Wallpaper", "org.kde.potd", "General"];
    d.writeConfig("Provider", "bing");
}
"""
    updates_dir = build_path("/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates")
    updates_dir.mkdir(parents=True, exist_ok=True)
    write_file(updates_dir / "set_bing_wallpaper.js", potd_script)

    # Add Weather Report to the system tray and configure Environment Canada's
    # Toronto station.  Both compact-mode and badge display are enabled so the
    # temperature appears over the widget icon.
    weather_script = """\
const weatherWidget = "org.kde.plasma.weather";
const weatherProvider = "envcan";
const weatherPlaceDisplayName = "Toronto, ON";
const weatherPlaceInfo = "ON|s0000458";
const plasmaConfig = ConfigFile("plasma-org.kde.plasma.desktop-appletsrc", "Containments");

function configureWeatherApplet(appletConfig) {
    const configuration = ConfigFile(appletConfig, "Configuration");
    const appearance = ConfigFile(configuration, "Appearance");
    appearance.writeEntry("showTemperatureInCompactMode", true);
    appearance.writeEntry("showTemperatureInBadge", true);

    const weatherStation = ConfigFile(configuration, "WeatherStation");
    weatherStation.writeEntry("placeDisplayName", weatherPlaceDisplayName);
    weatherStation.writeEntry("placeInfo", weatherPlaceInfo);
    weatherStation.writeEntry("provider", weatherProvider);
}

function configureWeatherChildren(panel, systemTray) {
    const panelConfig = ConfigFile(plasmaConfig, String(panel.id));
    const appletsConfig = ConfigFile(panelConfig, "Applets");
    const systemTrayConfig = ConfigFile(appletsConfig, String(systemTray.id));
    const childAppletsConfig = ConfigFile(systemTrayConfig, "Applets");
    let configured = false;

    for (const childId of childAppletsConfig.groupList) {
        const childConfig = ConfigFile(childAppletsConfig, String(childId));
        if (childConfig.readEntry("plugin") === weatherWidget) {
            configureWeatherApplet(childConfig);
            configured = true;
        }
    }
    return configured;
}

for (const panel of panels()) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        const existing = widget.readConfig("extraItems", "");
        const extraItems = existing ? existing.split(",") : [];
        if (extraItems.indexOf(weatherWidget) === -1) {
            extraItems.push(weatherWidget);
            widget.writeConfig("extraItems", extraItems.join(","));
        }

        // Reload after adding the item so Plasma creates its child applet
        // configuration before the station and appearance settings are set.
        widget.reloadConfig();
        if (configureWeatherChildren(panel, widget)) {
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "setup_weather_widget.js", weather_script)

    # The first weather migration can finish before Plasma has materialized
    # the system-tray child applet's configuration.  A versioned follow-up
    # repairs existing profiles, including profiles where the first migration
    # is already recorded as performed.
    weather_followup_script = """\
const weatherWidget = "org.kde.plasma.weather";
const weatherProvider = "envcan";
const weatherPlaceDisplayName = "Toronto, ON";
const weatherPlaceInfo = "ON|s0000458";

function configureWeatherApplet(appletConfig) {
    const configuration = ConfigFile(appletConfig, "Configuration");
    const appearance = ConfigFile(configuration, "Appearance");
    appearance.writeEntry("showTemperatureInCompactMode", true);
    appearance.writeEntry("showTemperatureInBadge", true);

    const weatherStation = ConfigFile(configuration, "WeatherStation");
    weatherStation.writeEntry("placeDisplayName", weatherPlaceDisplayName);
    weatherStation.writeEntry("placeInfo", weatherPlaceInfo);
    weatherStation.writeEntry("provider", weatherProvider);
}

function configureWeatherChildren(panel, systemTray) {
    const plasmaConfig = ConfigFile(
        "plasma-org.kde.plasma.desktop-appletsrc", "Containments"
    );
    const panelConfig = ConfigFile(plasmaConfig, String(panel.id));
    const appletsConfig = ConfigFile(panelConfig, "Applets");
    const systemTrayConfig = ConfigFile(appletsConfig, String(systemTray.id));
    const childAppletsConfig = ConfigFile(systemTrayConfig, "Applets");
    let configured = false;

    for (const childId of childAppletsConfig.groupList) {
        const childConfig = ConfigFile(childAppletsConfig, String(childId));
        if (childConfig.readEntry("plugin") === weatherWidget) {
            configureWeatherApplet(childConfig);
            configured = true;
        }
    }
    return configured;
}

function updateWeatherTrayVisibility(systemTray) {
    systemTray.currentConfigGroup = ["General"];
    const existingExtra = systemTray.readConfig("extraItems", "");
    const extraItems = existingExtra ? existingExtra.split(",") : [];
    const existingHidden = systemTray.readConfig("hiddenItems", "");
    const hiddenItems = existingHidden ? existingHidden.split(",") : [];
    const existingShown = systemTray.readConfig("shownItems", "");
    const shownItems = existingShown ? existingShown.split(",") : [];
    let changed = false;

    if (extraItems.indexOf(weatherWidget) === -1) {
        extraItems.push(weatherWidget);
        systemTray.writeConfig("extraItems", extraItems.join(","));
        changed = true;
    }

    const hiddenIndex = hiddenItems.indexOf(weatherWidget);
    if (hiddenIndex !== -1) {
        hiddenItems.splice(hiddenIndex, 1);
        systemTray.writeConfig("hiddenItems", hiddenItems.join(","));
        changed = true;
    }

    if (shownItems.indexOf(weatherWidget) === -1) {
        shownItems.push(weatherWidget);
        systemTray.writeConfig("shownItems", shownItems.join(","));
        changed = true;
    }

    return changed;
}

for (const panel of panels()) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        // Ensure the applet is enabled and visible before configuring the
        // child group created by the system tray.
        if (updateWeatherTrayVisibility(widget)) {
            widget.reloadConfig();
        }
        if (configureWeatherChildren(panel, widget)) {
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "setup_weather_widget_v2.js", weather_followup_script)

    # Keep the battery and network indicators always visible in the system tray.
    hide_devicenotifier_script = """\
var allPanels = panels();
for (var i = 0; i < allPanels.length; i++) {
    var widgets = allPanels[i].widgets();
    for (var j = 0; j < widgets.length; j++) {
        var w = widgets[j];
        if (w.type === "org.kde.plasma.systemtray") {
            w.currentConfigGroup = ["General"];
            var existingHidden = w.readConfig("hiddenItems", "");
            var hiddenItems = existingHidden ? existingHidden.split(",") : [];
            var existingShown = w.readConfig("shownItems", "");
            var shownItems = existingShown ? existingShown.split(",") : [];
            var alwaysShown = [
                "org.kde.plasma.battery",
                "org.kde.plasma.networkmanagement",
                "org.kde.plasma.notifications",
                "org.kde.plasma.brightness"
            ];
            var hiddenChanged = false;
            var shownChanged = false;
            for (var k = 0; k < alwaysShown.length; k++) {
                var item = alwaysShown[k];
                var hiddenIndex = hiddenItems.indexOf(item);
                if (hiddenIndex !== -1) {
                    hiddenItems.splice(hiddenIndex, 1);
                    hiddenChanged = true;
                }
                if (shownItems.indexOf(item) === -1) {
                    shownItems.push(item);
                    shownChanged = true;
                }
            }
            if (hiddenChanged) {
                w.writeConfig("hiddenItems", hiddenItems.join(","));
            }
            if (shownChanged) {
                w.writeConfig("shownItems", shownItems.join(","));
            }
        }
    }
}
"""
    write_file(updates_dir / "hide_devicenotifier.js", hide_devicenotifier_script)

    # Keep the notification icon in the main tray even when its queue is empty.
    # Otherwise Plasma treats it as passive and moves it behind the overflow
    # arrow, bringing the arrow back after notifications are cleared.
    keep_notifications_visible_script = """\
const notificationWidget = "org.kde.plasma.notifications";

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (const widget of widgets) {
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        const existingExtra = widget.readConfig("extraItems", "");
        const extraItems = existingExtra ? existingExtra.split(",") : [];
        const existingHidden = widget.readConfig("hiddenItems", "");
        const hiddenItems = existingHidden ? existingHidden.split(",") : [];
        const existingShown = widget.readConfig("shownItems", "");
        const shownItems = existingShown ? existingShown.split(",") : [];
        let changed = false;

        if (extraItems.indexOf(notificationWidget) === -1) {
            extraItems.push(notificationWidget);
            widget.writeConfig("extraItems", extraItems.join(","));
            changed = true;
        }

        const hiddenIndex = hiddenItems.indexOf(notificationWidget);
        if (hiddenIndex !== -1) {
            hiddenItems.splice(hiddenIndex, 1);
            widget.writeConfig("hiddenItems", hiddenItems.join(","));
            changed = true;
        }

        if (shownItems.indexOf(notificationWidget) === -1) {
            shownItems.push(notificationWidget);
            widget.writeConfig("shownItems", shownItems.join(","));
            changed = true;
        }

        if (changed) {
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "keep_notifications_visible.js", keep_notifications_visible_script)

    # Keep the power-control icon in the main tray instead of the overflow.
    keep_power_management_visible_script = """\
const powerManagementWidgets = [
    "org.kde.plasma.battery",
    "org.kde.plasma.brightness"
];

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (const widget of widgets) {
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        const existingExtra = widget.readConfig("extraItems", "");
        const extraItems = existingExtra ? existingExtra.split(",") : [];
        const existingHidden = widget.readConfig("hiddenItems", "");
        const hiddenItems = existingHidden ? existingHidden.split(",") : [];
        const existingShown = widget.readConfig("shownItems", "");
        const shownItems = existingShown ? existingShown.split(",") : [];
        let changed = false;

        for (const item of powerManagementWidgets) {
            if (extraItems.indexOf(item) === -1) {
                extraItems.push(item);
                changed = true;
            }

            const hiddenIndex = hiddenItems.indexOf(item);
            if (hiddenIndex !== -1) {
                hiddenItems.splice(hiddenIndex, 1);
                changed = true;
            }

            if (shownItems.indexOf(item) === -1) {
                shownItems.push(item);
                changed = true;
            }
        }

        if (changed) {
            widget.writeConfig("extraItems", extraItems.join(","));
            widget.writeConfig("hiddenItems", hiddenItems.join(","));
            widget.writeConfig("shownItems", shownItems.join(","));
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "keep_power_management_visible.js", keep_power_management_visible_script)

    if hostname == "desktop":
        # Hide the Power Management applet on the desktop.  Removing it from
        # the enabled tray applets keeps it out of both the panel and its
        # overflow without affecting the laptop power controls.
        hide_power_management_script = """\
const powerManagementWidget = "org.kde.plasma.battery";

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (const widget of widgets) {
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        for (const key of ["extraItems", "hiddenItems", "shownItems"]) {
            const current = widget.readConfig(key, "");
            const existingItems = current ? current.split(",") : [];
            const remainingItems = [];
            for (const item of existingItems) {
                if (item !== powerManagementWidget) {
                    remainingItems.push(item);
                }
            }

            if (remainingItems.length !== existingItems.length) {
                widget.writeConfig(key, remainingItems.join(","));
            }
        }
    }
}
"""
        write_file(
            updates_dir / "hide_power_management.js",
            hide_power_management_script,
        )

    # Keep KDE Connect in the main tray instead of the overflow.  It is a
    # passive applet when no phone is connected, so shownItems is needed in
    # addition to extraItems to prevent Plasma from hiding it automatically.
    keep_kdeconnect_visible_script = """\
const kdeConnectWidget = "org.kde.kdeconnect";

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (const widget of widgets) {
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        const existingExtra = widget.readConfig("extraItems", "");
        const extraItems = existingExtra ? existingExtra.split(",") : [];
        const existingHidden = widget.readConfig("hiddenItems", "");
        const hiddenItems = existingHidden ? existingHidden.split(",") : [];
        const existingShown = widget.readConfig("shownItems", "");
        const shownItems = existingShown ? existingShown.split(",") : [];
        let changed = false;

        if (extraItems.indexOf(kdeConnectWidget) === -1) {
            extraItems.push(kdeConnectWidget);
            changed = true;
        }

        const hiddenIndex = hiddenItems.indexOf(kdeConnectWidget);
        if (hiddenIndex !== -1) {
            hiddenItems.splice(hiddenIndex, 1);
            changed = true;
        }

        if (shownItems.indexOf(kdeConnectWidget) === -1) {
            shownItems.push(kdeConnectWidget);
            changed = true;
        }

        if (changed) {
            widget.writeConfig("extraItems", extraItems.join(","));
            widget.writeConfig("hiddenItems", hiddenItems.join(","));
            widget.writeConfig("shownItems", shownItems.join(","));
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "keep_kdeconnect_visible.js", keep_kdeconnect_visible_script)


    # Disable unused system-tray entries so Plasma has no overflow popup, and
    # remove the separate Peek at Desktop button from the panel.
    remove_unused_tray_items_script = """\
const disabledTrayItems = [
    "org.kde.plasma.clipboard",
    "org.kde.plasma.devicenotifier",
    "org.kde.plasma.vault",
    "org.kde.kscreen",
    "org.kde.plasma.printmanager"
];

function removeTrayItems(value) {
    const existing = value ? value.split(",") : [];
    const remaining = [];
    for (const item of existing) {
        if (disabledTrayItems.indexOf(item) === -1) {
            remaining.push(item);
        }
    }
    return remaining;
}

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (let i = widgets.length - 1; i >= 0; i--) {
        const widget = widgets[i];
        if (widget.type === "org.kde.plasma.showdesktop") {
            widget.remove();
            continue;
        }

        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        let changed = false;
        for (const key of ["extraItems", "hiddenItems", "shownItems"]) {
            const current = widget.readConfig(key, "");
            const remaining = removeTrayItems(current);
            if (remaining.length !== (current ? current.split(",").length : 0)) {
                widget.writeConfig(key, remaining.join(","));
                changed = true;
            }
        }
        if (changed) {
            widget.reloadConfig();
        }
    }
}
"""
    write_file(updates_dir / "remove_unused_tray_items.js", remove_unused_tray_items_script)

    # Hide Plasma's Media Player applet from the system-tray overflow.  It is
    # an explicitly enabled tray applet, so removing it from extraItems
    # disables it without touching the visibility preferences for other tray
    # entries.  Do not reload the live system tray here: removing a child
    # applet during the migration can leave Plasma's tray model stale.
    hide_media_controller_script = """\
const mediaControllerWidget = "org.kde.plasma.mediacontroller";

for (const panel of panels()) {
    const widgets = panel.widgets();
    for (const widget of widgets) {
        if (widget.type !== "org.kde.plasma.systemtray") {
            continue;
        }

        widget.currentConfigGroup = ["General"];
        const current = widget.readConfig("extraItems", "");
        const existingItems = current ? current.split(",") : [];
        const remainingItems = [];
        for (const item of existingItems) {
            if (item !== mediaControllerWidget) {
                remainingItems.push(item);
            }
        }

        if (remainingItems.length !== existingItems.length) {
            widget.writeConfig("extraItems", remainingItems.join(","));
        }
    }
}
"""
    write_file(updates_dir / "hide_media_controller.js", hide_media_controller_script)

    # Remove default pinned taskbar launchers (Dolphin, Discover, Settings)
    # Defaults are hardcoded in the taskmanager .so; override via desktop script
    clear_launchers_script = """\
var allPanels = panels();
for (var i = 0; i < allPanels.length; i++) {
    var widgets = allPanels[i].widgets();
    for (var j = 0; j < widgets.length; j++) {
        var w = widgets[j];
        if (w.type === "org.kde.plasma.icontasks") {
            w.currentConfigGroup = ["General"];
            w.writeConfig("launchers", "");
        }
    }
}
"""
    write_file(updates_dir / "clear_taskbar_launchers.js", clear_launchers_script)

    # Use the custom Kickoff variant that keeps application categories in the
    # source model but hides them from the launcher's sidebar.  Replacing the
    # plugin entry in ConfigFile is not enough: the old applet is already
    # loaded when update scripts run, and Plasma can save that in-memory old
    # applet back over the config on exit.  Replace the live widget instead.
    flat_launcher_script = """\
const defaultLauncher = "org.kde.plasma.kickoff";
const flatLauncher = "org.prosume.plasma.kickoffflat";
const plasmaConfig = ConfigFile("plasma-org.kde.plasma.desktop-appletsrc", "Containments");

function writeAppletOrder(panel, order) {
    const panelConfig = ConfigFile(plasmaConfig, String(panel.id));
    const generalConfig = ConfigFile(panelConfig, "General");
    generalConfig.writeEntry("AppletOrder", order.join(";"));
}

function readAppletOrder(panel) {
    const panelConfig = ConfigFile(plasmaConfig, String(panel.id));
    const generalConfig = ConfigFile(panelConfig, "General");
    const configuredOrder = generalConfig.readEntry("AppletOrder", "");
    if (configuredOrder) {
        return String(configuredOrder).split(";");
    }

    const fallbackOrder = [];
    for (const widgetId of panel.widgetIds) {
        fallbackOrder.push(String(widgetId));
    }
    return fallbackOrder;
}

for (const panel of panels()) {
    const launchers = panel.widgets(defaultLauncher);
    for (let i = launchers.length - 1; i >= 0; i--) {
        const launcher = launchers[i];
        const oldOrder = readAppletOrder(panel);
        const desiredOrder = [];
        let replacementIncluded = false;

        // Create the replacement first so a missing/broken custom widget does
        // not remove the working stock launcher.
        const replacement = panel.addWidget(flatLauncher);
        if (!replacement || replacement.type !== flatLauncher) {
            continue;
        }

        for (const widgetId of oldOrder) {
            if (String(widgetId) === String(launcher.id)) {
                desiredOrder.push(String(replacement.id));
                replacementIncluded = true;
            } else {
                desiredOrder.push(String(widgetId));
            }
        }
        if (!replacementIncluded) {
            desiredOrder.push(String(replacement.id));
        }

        launcher.remove();
        writeAppletOrder(panel, desiredOrder);
    }
}
"""
    write_file(updates_dir / "use_flat_application_launcher_replace.js", flat_launcher_script)

    # Disable Baloo file indexer (not needed, causes crashes with some PDFs)
    chroot(f"sudo -u {username} balooctl6 disable")


def _disable_idle_screen_lock(username: str) -> None:
    """Keep display blanking without locking on idle or resume."""
    for key in ("Autolock", "LockOnResume"):
        chroot(
            f"sudo -u {username} kwriteconfig6 --file kscreenlockerrc "
            f"--group Daemon --key {key} false"
        )


def _setup_dolphin_places(
    username: str,
    main_disk: str,
    main_partition_name: str | None,
    show_nextcloud: bool,
) -> None:
    """Configure Dolphin's Places list and system-device visibility."""
    main_partition = get_partition(main_disk, 2)
    root_device = "/dev/mapper/root"
    xbel_content = _render_dolphin_places(
        username,
        show_nextcloud,
        main_partition_name is not None,
        _udisks_udi(main_partition),
        _device_uuid(main_partition),
        _udisks_udi(root_device),
        _device_uuid(root_device),
    )

    home = f"/home/{username}"
    places_path = user_home(username) / ".local/share/user-places.xbel"
    write_file(places_path, xbel_content)
    chroot(f"chown {username}:{username} {home}/.local/share/user-places.xbel")


def _render_dolphin_places(
    username: str,
    show_nextcloud: bool,
    show_main_partition: bool,
    main_partition_udi: str,
    main_partition_uuid: str,
    root_udi: str,
    root_uuid: str,
) -> str:
    """Render the XBEL state used for a host's Dolphin sidebar."""
    home = f"/home/{username}"
    bookmarks = _xbel_bookmark(
        "Home", f"file://{home}", "user-home", "default/0", True
    )
    bookmarks += _xbel_bookmark(
        "Downloads", f"file://{home}/Downloads", "folder-downloads", "default/3", True
    )

    if show_nextcloud:
        bookmarks += _xbel_bookmark(
            "Nextcloud",
            f"file://{home}/cloud/Nextcloud",
            "folder",
            "custom/1",
            False,
        )

    bookmarks += _xbel_bookmark(
        "Dropbox",
        f"file://{home}/cloud/Dropbox",
        "folder",
        "custom/0",
        False,
    )
    bookmarks += _xbel_bookmark(
        "Trash",
        "trash:/",
        "user-trash",
        "custom/2",
        False,
    )

    bookmarks += _xbel_bookmark(
        "Recent Files",
        "recentlyused:/files",
        "document-open-recent",
        "recent-files",
        True,
        hidden=True,
    )
    bookmarks += _xbel_bookmark(
        "Recent Locations",
        "recentlyused:/locations",
        "folder-open-recent",
        "recent-locations",
        True,
        hidden=True,
    )

    bookmarks += _xbel_device_separator(
        main_partition_udi,
        main_partition_uuid,
        hidden=not show_main_partition,
    )
    bookmarks += _xbel_device_separator(
        root_udi,
        root_uuid,
        hidden=True,
    )

    xbel_content = f"""\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xbel>
<xbel xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks" xmlns:kdepriv="http://www.kde.org/kdepriv" xmlns:mime="http://www.freedesktop.org/standards/shared-mime-info">
 <info>
  <metadata owner="http://www.kde.org">
   <kde_places_version>4</kde_places_version>
   <withRecentlyUsed>true</withRecentlyUsed>
   <GroupState-RecentlySaved-IsHidden>true</GroupState-RecentlySaved-IsHidden>
  </metadata>
 </info>
{bookmarks}</xbel>
"""
    return xbel_content


def _device_uuid(device: str) -> str:
    """Return the filesystem or partition UUID used by Dolphin's device record."""
    try:
        result = subprocess.run(
            ["blkid", "-s", "UUID", "-o", "value", device],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"Could not read UUID for {device}") from error

    uuid = result.stdout.strip()
    if not uuid:
        raise RuntimeError(f"No UUID found for {device}")
    return uuid


def _udisks_udi(device: str) -> str:
    """Return the UDisks object path for a block device node."""
    device_name = Path(os.path.realpath(device)).name
    escaped_name = "".join(
        character
        if character.isalnum() or character == "_"
        else f"_{ord(character):02x}"
        for character in device_name
    )
    return f"/org/freedesktop/UDisks2/block_devices/{escaped_name}"


def _xbel_device_separator(udi: str, uuid: str, hidden: bool) -> str:
    """Generate a Dolphin device record used to persist its hidden state."""
    hidden_str = "true" if hidden else "false"
    return f""" <separator>
  <info>
   <metadata owner="http://www.kde.org">
    <UDI>{udi}</UDI>
    <uuid>{uuid}</uuid>
    <isSystemItem>true</isSystemItem>
    <IsHidden>{hidden_str}</IsHidden>
   </metadata>
  </info>
 </separator>
"""


def _xbel_bookmark(
    title: str,
    href: str,
    icon: str,
    entry_id: str,
    is_system: bool,
    hidden: bool = False,
) -> str:
    """Generate a single XBEL bookmark entry."""
    system_str = "true" if is_system else "false"
    hidden_line = "\n    <IsHidden>true</IsHidden>" if hidden else ""
    return f""" <bookmark href="{href}">
  <title>{title}</title>
  <info>
   <metadata owner="http://freedesktop.org">
    <bookmark:icon name="{icon}"/>
   </metadata>
   <metadata owner="http://www.kde.org">
    <ID>{entry_id}</ID>
    <isSystemItem>{system_str}</isSystemItem>{hidden_line}
   </metadata>
  </info>
 </bookmark>
"""


def _setup_gamemode_sessions(hostname: HostName, username: str) -> None:
    """Create gamescope session(s) for SDDM based on host type."""
    if hostname == "desktop":
        _setup_desktop_gamemode_sessions(username)
    elif hostname == "macbook":
        _setup_macbook_gamemode_session(username)
    elif hostname == "legion":
        _setup_legion_gamemode_session(username)
    elif hostname == "deck":
        _remove_deck_gamemode_session()


def _setup_desktop_gamemode_sessions(username: str) -> None:
    """Create two gamescope sessions for desktop: AOC (DP-1) and TV (DP-2)."""
    launcher = "/usr/local/bin/arch-setup-steam"

    # Session for AOC monitor (DP-1, 2560x1440 180Hz)
    aoc_script = f"""#!/bin/bash
# Gaming Mode (AOC) - gamescope on DP-1
gamescope -O DP-1 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-aoc"), aoc_script, mode=0o755)

    aoc_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (AOC)
Comment=Gamescope on AOC monitor (DP-1)
Exec=/usr/local/bin/gamemode-aoc
TryExec=/usr/local/bin/gamemode-aoc
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-aoc.desktop"), aoc_desktop)

    # Session for Sony TV (DP-2, 3840x2160 120Hz)
    tv_script = f"""#!/bin/bash
# Gaming Mode (TV) - gamescope on DP-2
gamescope -O DP-2 --hdr-enabled --adaptive-sync -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-tv"), tv_script, mode=0o755)

    tv_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode (TV)
Comment=Gamescope on Sony TV (DP-2)
Exec=/usr/local/bin/gamemode-tv
TryExec=/usr/local/bin/gamemode-tv
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode-tv.desktop"), tv_desktop)


def _setup_macbook_gamemode_session(username: str) -> None:
    """Create gamescope session for the MacBook on its native display."""
    launcher = "/usr/local/bin/arch-setup-steam"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - gamescope on native display
gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _setup_legion_gamemode_session(username: str) -> None:
    """Create an NVIDIA-offloaded gamescope session for the Legion."""
    launcher = "/usr/local/bin/arch-setup-steam"

    gamemode_script = f"""#!/bin/bash
# Gaming Mode - NVIDIA dGPU gamescope session
prime-run gamescope -- {launcher}
"""
    write_file(build_path("/usr/local/bin/gamemode-session"), gamemode_script, mode=0o755)

    session_desktop = """[Desktop Entry]
Type=Application
Name=Gaming Mode
Comment=Gamescope gaming mode (NVIDIA GPU)
Exec=/usr/local/bin/gamemode-session
TryExec=/usr/local/bin/gamemode-session
DesktopNames=gamescope
"""
    write_file(build_path("/usr/share/wayland-sessions/gamemode.desktop"), session_desktop)


def _remove_deck_gamemode_session() -> None:
    """Remove the Deck gamescope session from older images."""
    for path in (
        build_path("/usr/local/bin/gamemode-session"),
        build_path("/usr/share/wayland-sessions/gamemode.desktop"),
    ):
        if path.exists() or path.is_symlink():
            path.unlink()

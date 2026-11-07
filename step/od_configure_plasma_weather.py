from util.shell import write_file, build_path, HostName

def _setup_weather_widget_repair(hostname: HostName) -> None:
    """Configure the weather applet after Plasma has created its tray child."""
    weather_script = r'''#!/bin/bash
set -u

# Show the weather as a standalone panel widget left of the clock, so the
# temperature is printed next to the icon instead of as a badge covering it.
read -r -d '' plasma_script <<'PLASMA_SCRIPT' || true
const weatherWidget = "org.kde.plasma.weather";
const weatherProvider = "envcan";
const weatherPlaceDisplayName = "Toronto, ON";
const weatherPlaceInfo = "ON|s0000458";

function removeWeatherFromTray(systemTray) {
    systemTray.currentConfigGroup = ["General"];
    let changed = false;
    for (const key of ["extraItems", "hiddenItems", "shownItems"]) {
        const existing = systemTray.readConfig(key, "");
        const items = existing ? String(existing).split(",") : [];
        const index = items.indexOf(weatherWidget);
        if (index !== -1) {
            items.splice(index, 1);
            systemTray.writeConfig(key, items.join(","));
            changed = true;
        }
    }
    if (changed) {
        systemTray.reloadConfig();
    }
    return changed;
}

function findWidget(panel, type) {
    for (const widgetId of panel.widgetIds) {
        const widget = panel.widgetById(widgetId);
        if (widget && widget.type === type) {
            return widget;
        }
    }
    return null;
}

let result = "waiting";
for (const panel of panels()) {
    const systemTray = findWidget(panel, "org.kde.plasma.systemtray");
    if (!systemTray) {
        continue;
    }

    let changed = removeWeatherFromTray(systemTray);
    let weather = findWidget(panel, weatherWidget);
    if (!weather) {
        weather = panel.addWidget(weatherWidget);
        changed = true;
    }
    if (!weather) {
        continue;
    }

    weather.currentConfigGroup = ["Appearance"];
    weather.writeConfig("showTemperatureInCompactMode", true);
    weather.writeConfig("showTemperatureInBadge", false);
    weather.currentConfigGroup = ["WeatherStation"];
    weather.writeConfig("placeDisplayName", weatherPlaceDisplayName);
    weather.writeConfig("placeInfo", weatherPlaceInfo);
    weather.writeConfig("provider", weatherProvider);
    weather.reloadConfig();

    // Anchor the weather to the clock, falling back to the tray without one.
    const clock = findWidget(panel, "org.kde.plasma.digitalclock");
    const anchor = clock ? clock : systemTray;

    result = "configured:" + panel.id + ":" + anchor.id + ":" + weather.id
        + ":" + (changed ? "changed" : "ok");
    break;
}

print(result);
PLASMA_SCRIPT

applets_config=plasma-org.kde.plasma.desktop-appletsrc

wait_for_plasmashell() {
    for reload_attempt in {1..30}; do
        if /usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
            org.kde.PlasmaShell.evaluateScript 'print("ready")' \
            >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    return 1
}

# Plasma appends new panel widgets, so move the weather widget in front of the
# clock while plasmashell is stopped. A running shell would write its own
# in-memory order back over the file on exit.
place_weather_before_anchor() {
    local panel_id=$1 anchor_id=$2 weather_id=$3 status=$4
    local current items=() ordered=() item

    current="$(/usr/bin/kreadconfig6 --file "$applets_config" \
        --group Containments --group "$panel_id" --group General \
        --key AppletOrder)"
    if [[ "$status" == "ok" && ";$current;" == *";$weather_id;$anchor_id;"* ]]; then
        return 0
    fi

    /usr/bin/systemctl --user stop plasma-plasmashell.service || return 1
    current="$(/usr/bin/kreadconfig6 --file "$applets_config" \
        --group Containments --group "$panel_id" --group General \
        --key AppletOrder)"
    IFS=';' read -ra items <<< "$current"
    for item in "${items[@]}"; do
        [[ "$item" == "$weather_id" ]] && continue
        [[ "$item" == "$anchor_id" ]] && ordered+=("$weather_id")
        ordered+=("$item")
    done
    /usr/bin/kwriteconfig6 --file "$applets_config" \
        --group Containments --group "$panel_id" --group General \
        --key AppletOrder "$(IFS=';'; echo "${ordered[*]}")"
    /usr/bin/systemctl --user start plasma-plasmashell.service || return 1
    wait_for_plasmashell
}

for attempt in {1..90}; do
    state="$(/usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
        org.kde.PlasmaShell.evaluateScript "$plasma_script" \
        2>/dev/null || true)"
    if [[ "$state" == configured:* ]]; then
        IFS=: read -r _ panel_id anchor_id weather_id status <<< "$state"
        if ! place_weather_before_anchor \
            "$panel_id" "$anchor_id" "$weather_id" "$status"; then
            echo "Could not reload Plasma after configuring the Toronto weather widget" >&2
            exit 1
        fi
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
TimeoutStartSec=150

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

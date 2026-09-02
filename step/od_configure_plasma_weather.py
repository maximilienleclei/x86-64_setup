from util.shell import write_file, build_path, HostName

def _setup_weather_widget_repair(hostname: HostName) -> None:
    """Configure the weather applet after Plasma has created its tray child."""
    weather_script = r'''#!/bin/bash
set -u

read -r -d '' plasma_script <<'PLASMA_SCRIPT' || true
const weatherWidget = "org.kde.plasma.weather";
const weatherProvider = "bbcukmet";
const weatherPlaceDisplayName = "Toronto, Canada, CA";
const weatherPlaceInfo = "Toronto, Canada, CA|6167865";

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

reload_plasmashell() {
    /usr/bin/systemctl --user restart plasma-plasmashell.service || return 1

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

for attempt in {1..90}; do
    state="$(/usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
        org.kde.PlasmaShell.evaluateScript "$plasma_script" \
        2>/dev/null || true)"
    if [[ "$state" == *"configured"* ]]; then
        if ! reload_plasmashell; then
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

#!/bin/bash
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

    for _ in {1..30}; do
        if /usr/bin/qdbus6 org.kde.plasmashell /PlasmaShell \
            org.kde.PlasmaShell.evaluateScript 'print("ready")' \
            >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    return 1
}

# The script finds the weather applet in the applets file on disk, but
# Plasma writes the tray's child applets there only when the shell stops.
# Before the first try the shell was often restarted by the panel repair
# anyway; when it was not, nothing ever wrote them. If the applet is still
# missing after a while, restart the shell once so it saves them.
flushed=0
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
    if [[ "$state" == *"waiting"* && "$flushed" -eq 0 && "$attempt" -ge 15 ]]; then
        flushed=1
        echo "Restarting Plasma so it saves the tray's applets"
        reload_plasmashell || true
    fi
    sleep 1
done

echo "Could not configure the Toronto weather widget" >&2
exit 1

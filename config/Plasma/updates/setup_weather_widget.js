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

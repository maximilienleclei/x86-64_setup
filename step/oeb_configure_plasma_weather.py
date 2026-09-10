from util.shell import build_path, write_file


def _setup_plasma_weather(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Install first-login Plasma weather configuration migrations."""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)

    # Add Weather Report to the system tray and configure Environment Canada's
    # Toronto station. Both compact-mode and badge display are enabled so the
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
    write_file_fn(updates_dir / "setup_weather_widget.js", weather_script)

    # The first weather migration can finish before Plasma has materialized
    # the system-tray child applet's configuration. A versioned follow-up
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
    write_file_fn(updates_dir / "setup_weather_widget_v2.js", weather_followup_script)

    # A new migration is needed for profiles that have already recorded the
    # earlier weather migrations as complete.
    write_file_fn(updates_dir / "setup_weather_widget_v3.js", weather_followup_script)

    # Existing profiles may already have recorded v3, so provide one more
    # migration to ensure they use the selected Environment Canada provider.
    write_file_fn(updates_dir / "setup_weather_widget_v4.js", weather_followup_script)

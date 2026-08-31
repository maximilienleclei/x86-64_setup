from util.shell import chroot, write_file, build_path, HostName

def _setup_kde_settings(username: str, hostname: HostName) -> None:
    """Configure KDE Plasma settings."""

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

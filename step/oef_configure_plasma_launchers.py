from util.shell import build_path, write_file


def _setup_plasma_launchers(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Remove default taskbar pins and replace Kickoff with the flat variant."""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)

    # Remove default pinned taskbar launchers (Dolphin, Discover, Settings).
    # Defaults are hardcoded in the taskmanager .so; override via desktop script.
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
    write_file_fn(updates_dir / "clear_taskbar_launchers.js", clear_launchers_script)

    # Use the custom Kickoff variant that keeps application categories in the
    # source model but hides them from the launcher's sidebar. Replacing the
    # plugin entry in ConfigFile is not enough: the old applet is already
    # loaded when update scripts run, and Plasma can save that in-memory old
    # applet back over the config on exit. Replace the live widget instead.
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
    write_file_fn(
        updates_dir / "use_flat_application_launcher_replace.js",
        flat_launcher_script,
    )

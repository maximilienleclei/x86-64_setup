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

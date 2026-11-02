PANEL_SETUP_SCRIPT = r'''const connectorScreen = screenForConnector("${target_output}");
const requestedScreen = connectorScreen >= 0 ? connectorScreen : ${target_screen};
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
'''

PANEL_HEALTH_SCRIPT = r'''const connectorScreen = screenForConnector("${target_output}");
const requestedScreen = connectorScreen >= 0 ? connectorScreen : ${target_screen};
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
'''

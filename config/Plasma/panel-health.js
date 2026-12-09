const connectorScreen = screenForConnector("${target_output}");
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

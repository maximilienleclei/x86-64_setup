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

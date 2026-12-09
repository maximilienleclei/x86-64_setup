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

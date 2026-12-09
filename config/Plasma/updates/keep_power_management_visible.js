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

const inputMethodWidget = "org.kde.plasma.manage-inputmethod";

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

        if (extraItems.indexOf(inputMethodWidget) === -1) {
            extraItems.push(inputMethodWidget);
            widget.writeConfig("extraItems", extraItems.join(","));
            changed = true;
        }

        const hiddenIndex = hiddenItems.indexOf(inputMethodWidget);
        if (hiddenIndex !== -1) {
            hiddenItems.splice(hiddenIndex, 1);
            widget.writeConfig("hiddenItems", hiddenItems.join(","));
            changed = true;
        }

        if (shownItems.indexOf(inputMethodWidget) === -1) {
            shownItems.push(inputMethodWidget);
            widget.writeConfig("shownItems", shownItems.join(","));
            changed = true;
        }

        if (changed) {
            widget.reloadConfig();
        }
    }
}

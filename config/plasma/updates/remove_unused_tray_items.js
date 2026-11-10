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

from util.shell import build_path, write_file


def _setup_core_tray_visibility(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Keep core battery, network, notification, and power icons visible."""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)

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
    write_file_fn(updates_dir / "hide_devicenotifier.js", hide_devicenotifier_script)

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
    write_file_fn(
        updates_dir / "keep_notifications_visible.js",
        keep_notifications_visible_script,
    )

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
    write_file_fn(
        updates_dir / "keep_power_management_visible.js",
        keep_power_management_visible_script,
    )

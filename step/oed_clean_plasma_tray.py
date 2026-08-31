from util.shell import HostName, build_path, write_file


def _setup_tray_cleanup(
    hostname: HostName,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Remove unwanted tray entries and the desktop power applet."""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)

    if hostname == "desktop":
        # Hide the Power Management applet on the desktop. Removing it from
        # the enabled tray applets keeps it out of both the panel and its
        # overflow without affecting the laptop power controls.
        hide_power_management_script = """\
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
"""
        write_file_fn(
            updates_dir / "hide_power_management.js",
            hide_power_management_script,
        )

    # Disable unused system-tray entries so Plasma has no overflow popup, and
    # remove the separate Peek at Desktop button from the panel.
    remove_unused_tray_items_script = """\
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
"""
    write_file_fn(
        updates_dir / "remove_unused_tray_items.js",
        remove_unused_tray_items_script,
    )

    # Hide Plasma's Media Player applet from the system-tray overflow. It is
    # explicitly enabled, so removing it from extraItems disables it without
    # touching visibility preferences for other tray entries.
    hide_media_controller_script = """\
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
"""
    write_file_fn(
        updates_dir / "hide_media_controller.js",
        hide_media_controller_script,
    )

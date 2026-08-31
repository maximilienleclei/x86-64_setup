from util.shell import build_path, write_file


def _setup_kdeconnect_tray_visibility(
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
) -> None:
    """Keep KDE Connect in the main tray instead of its overflow."""
    updates_dir = build_path_fn(
        "/usr/share/plasma/shells/org.kde.plasma.desktop/contents/updates"
    )
    updates_dir.mkdir(parents=True, exist_ok=True)
    keep_kdeconnect_visible_script = """\
const kdeConnectWidget = "org.kde.kdeconnect";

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

        if (extraItems.indexOf(kdeConnectWidget) === -1) {
            extraItems.push(kdeConnectWidget);
            changed = true;
        }

        const hiddenIndex = hiddenItems.indexOf(kdeConnectWidget);
        if (hiddenIndex !== -1) {
            hiddenItems.splice(hiddenIndex, 1);
            changed = true;
        }

        if (shownItems.indexOf(kdeConnectWidget) === -1) {
            shownItems.push(kdeConnectWidget);
            changed = true;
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
        updates_dir / "keep_kdeconnect_visible.js",
        keep_kdeconnect_visible_script,
    )

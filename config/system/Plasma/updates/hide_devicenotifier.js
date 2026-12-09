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

// Konsole's windows, all of them (menu bar, tabs, text), are translucent
// unless maximized or full screen, like the panel next to a maximized window.
const TRANSLUCENT = 0.8;
const MAXIMIZE_FULL = 3; // KWin::MaximizeMode: vertical | horizontal

function isKonsole(window) {
    return window.normalWindow && String(window.resourceClass) === "org.kde.konsole";
}

function update(window) {
    const solid = window.fullScreen || window.maximizeMode === MAXIMIZE_FULL;
    window.opacity = solid ? 1 : TRANSLUCENT;
}

function track(window) {
    if (!isKonsole(window)) {
        return;
    }
    window.maximizedChanged.connect(() => update(window));
    window.fullScreenChanged.connect(() => update(window));
    update(window);
}

workspace.windowList().forEach(track);
workspace.windowAdded.connect(track);

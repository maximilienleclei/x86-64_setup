// Every application window, all of it (menu bar, tabs, contents), is
// translucent: solid when maximized or full screen, and only faintly
// translucent when another window is under it, so the one below barely shows
// through.
const TRANSLUCENT = 0.8;
const OVER_A_WINDOW = 0.95;
const MAXIMIZE_FULL = 3; // KWin::MaximizeMode: vertical | horizontal

// Application windows only: dialogs, menus and the like stay solid.
function isTranslucent(window) {
    return window.normalWindow;
}

function onCurrentDesktop(window) {
    if (window.onAllDesktops) {
        return true;
    }
    const current = workspace.currentDesktop.id;
    return window.desktops.some((desktop) => desktop.id === current);
}

function shown(window) {
    return (window.normalWindow || window.dialog || window.utility)
        && !window.minimized && !window.hidden && onCurrentDesktop(window);
}

function overlap(a, b) {
    return a.x < b.x + b.width && b.x < a.x + a.width
        && a.y < b.y + b.height && b.y < a.y + a.height;
}

// A shown window below this one in the stacking order that it overlaps.
function windowUnder(window, stack) {
    const geometry = window.frameGeometry;
    for (const other of stack) {
        if (other === window) {
            return false;
        }
        if (shown(other) && overlap(geometry, other.frameGeometry)) {
            return true;
        }
    }
    return false;
}

function updateAll() {
    const stack = workspace.stackingOrder; // bottom to top
    for (const window of stack) {
        if (!isTranslucent(window)) {
            continue;
        }
        let opacity = TRANSLUCENT;
        if (window.fullScreen || window.maximizeMode === MAXIMIZE_FULL) {
            opacity = 1;
        } else if (windowUnder(window, stack)) {
            opacity = OVER_A_WINDOW;
        }
        if (window.opacity !== opacity) {
            window.opacity = opacity;
        }
    }
}

function watch(window) {
    // Any window moving, appearing or leaving may put one under a translucent one.
    for (const signal of [
        "frameGeometryChanged", "minimizedChanged", "desktopsChanged", "hiddenChanged",
        "maximizedChanged", "fullScreenChanged", "stackingOrderChanged",
    ]) {
        if (window[signal]) {
            window[signal].connect(updateAll);
        }
    }
    updateAll();
}

workspace.stackingOrder.forEach(watch);
workspace.windowAdded.connect(watch);
workspace.windowRemoved.connect(updateAll);
workspace.windowActivated.connect(updateAll);
workspace.currentDesktopChanged.connect(updateAll);

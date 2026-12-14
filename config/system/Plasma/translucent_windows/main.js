// Every application window, all of it (menu bar, tabs, contents), is
// translucent over the wallpaper only: solid when maximized, full screen, or
// when another window is under it, so no window is ever seen through another,
// as the panel turns solid when a window touches it.
const TRANSLUCENT = 0.9;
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
        const solid = window.fullScreen || window.maximizeMode === MAXIMIZE_FULL
            || windowUnder(window, stack);
        const opacity = solid ? 1 : TRANSLUCENT;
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

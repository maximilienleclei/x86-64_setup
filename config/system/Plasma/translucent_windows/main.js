// Every application window (menu bar, tabs, contents) is translucent over the
// wallpaper only: solid when maximized (or as large), full screen, or when
// another window is under it, so no window is ever seen through another.
// The start menu and the panel are translucent, but solid while a window is
// maximized or full screen, as that window is.
// A window's opacity is that of all of it: the translucent backgrounds effect
// (translucent_backgrounds/) makes its text and icons solid again.
const TRANSLUCENT = 0.8;
const MAXIMIZE_FULL = 3; // KWin::MaximizeMode: vertical | horizontal

// The start menu's popup sets this title (its FullRepresentation.qml).
const START_MENU = "x86-64-setup start menu";

function isStartMenu(window) {
    return window.appletPopup && String(window.caption) === START_MENU;
}

// Application windows and the start menu: dialogs, menus and the like stay solid.
function isTranslucent(window) {
    return window.normalWindow || isStartMenu(window);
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

// Maximized, full screen, or as large as a maximized window: one opened
// larger than the screen fills it without being maximized.
function maximized(window) {
    if (window.fullScreen || window.maximizeMode === MAXIMIZE_FULL) {
        return true;
    }
    const area = workspace.clientArea(KWin.MaximizeArea, window);
    const geometry = window.frameGeometry;
    return geometry.x <= area.x && geometry.y <= area.y
        && geometry.x + geometry.width >= area.x + area.width
        && geometry.y + geometry.height >= area.y + area.height;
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

// The panel is translucent (panel-setup.js); this script turns it solid while
// a window is maximized, where Plasma's own "adaptive" mode would turn it
// solid whenever any window merely touches it.
let panelOpacity = null;

function updatePanel(solid) {
    const opacity = solid ? "opaque" : "translucent";
    if (opacity === panelOpacity) {
        return;
    }
    panelOpacity = opacity;
    callDBus(
        "org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell", "evaluateScript",
        `panels().forEach((panel) => { panel.opacity = "${opacity}"; });`,
    );
}

// A closed window stays in the stacking order while it fades out, deleted
// (or not yet, gone: the one windowRemoved is for).
function updateAll(gone = null) {
    const stack = workspace.stackingOrder // bottom to top
        .filter((window) => window !== gone && !window.deleted);
    const anyMaximized = stack.some((window) => window.normalWindow && shown(window) && maximized(window));
    updatePanel(anyMaximized);
    for (const window of stack) {
        if (!isTranslucent(window)) {
            continue;
        }
        const solid = isStartMenu(window)
            ? anyMaximized
            : maximized(window) || windowUnder(window, stack);
        const opacity = solid ? 1 : TRANSLUCENT;
        if (window.opacity !== opacity) {
            window.opacity = opacity;
        }
    }
}

function watch(window) {
    // Any window moving, appearing or leaving may put one under a translucent
    // one, and the start menu's title comes after its window.
    for (const signal of [
        "frameGeometryChanged", "minimizedChanged", "desktopsChanged", "hiddenChanged",
        "maximizedChanged", "fullScreenChanged", "stackingOrderChanged", "captionChanged",
    ]) {
        if (window[signal]) {
            window[signal].connect(() => updateAll());
        }
    }
    updateAll();
}

workspace.stackingOrder.forEach(watch);
workspace.windowAdded.connect(watch);
workspace.windowRemoved.connect((window) => updateAll(window));
workspace.windowActivated.connect(() => updateAll());
workspace.currentDesktopChanged.connect(() => updateAll());

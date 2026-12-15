// Only KDE's applications: the others are solid (a game's or a video's dark
// scenes, a web page, would be seen through).
// Their windows (menu bar, tabs, contents) are 80 % opaque over the wallpaper
// only. Maximized (or as large), or with another window under it, one
// is 90 % opaque and what is behind it is blurred. Full screen, it is solid.
// The panel and the start menu are 80 % opaque too, and 90 % while a window is
// maximized or full screen. They draw their backgrounds themselves; this
// script tells them which.
// A window's opacity is that of all of it: the translucent backgrounds effect
// (translucent_backgrounds/) makes its text and icons solid again.
const TRANSLUCENT = 0.8;
// KWin's blur effect, as patched here (package/kwin/kwin.patch), blurs what is
// behind windows, panels and popups with an opacity from 0.85 to 1, excluded.
const COVERING = 0.9;
// For the panel and its popups, whose own background is translucent: too
// little to see, it only has KWin blur what is behind them.
const BLURRED = 0.99;
const MAXIMIZE_FULL = 3; // KWin::MaximizeMode: vertical | horizontal

// Solid too: the dark parts of a drawing or of a remote screen would be seen through.
const SOLID = ["org.kde.krita", "org.kde.krdc"];

// KDE's applications are named org.kde.<name>, but for System Settings.
function isTranslucentApplication(window) {
    const name = String(window.desktopFileName);
    if (SOLID.includes(name)) {
        return false;
    }
    return name.startsWith("org.kde.") || name === "systemsettings";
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

// The panel is translucent (panel-setup.js); this script turns it "opaque",
// which translucent_panel/ draws 90 % opaque, while a window is maximized,
// where Plasma's own "adaptive" mode would whenever any window touches it.
// The start menu, a widget of the panel, has a setting for it
// (solidBackground, in its main.xml).
const START_MENU = "org.prosume.plasma.kickoffflat";
let panelOpacity = null;

function updatePanel(covering) {
    const opacity = covering ? "opaque" : "translucent";
    if (opacity === panelOpacity) {
        return;
    }
    panelOpacity = opacity;
    callDBus(
        "org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell", "evaluateScript",
        `panels().forEach((panel) => {
            panel.opacity = "${opacity}";
            panel.widgets("${START_MENU}").forEach((menu) => {
                menu.currentConfigGroup = ["General"];
                menu.writeConfig("solidBackground", ${covering});
            });
        });`,
    );
}

function wantedOpacity(window, stack, anyMaximized) {
    if (window.dock || window.appletPopup) {
        return anyMaximized ? BLURRED : 1;
    }
    if (window.fullScreen || !isTranslucentApplication(window)) {
        return 1;
    }
    return maximized(window) || windowUnder(window, stack) ? COVERING : TRANSLUCENT;
}

// A closed window stays in the stacking order while it fades out, deleted
// (or not yet, gone: the one windowRemoved is for).
function updateAll(gone = null) {
    const stack = workspace.stackingOrder // bottom to top
        .filter((window) => window !== gone && !window.deleted);
    const anyMaximized = stack.some((window) => window.normalWindow && shown(window) && maximized(window));
    updatePanel(anyMaximized);
    for (const window of stack) {
        if (!window.normalWindow && !window.dock && !window.appletPopup) { // dialogs, menus and the like stay solid
            continue;
        }
        const opacity = wantedOpacity(window, stack, anyMaximized);
        if (window.opacity !== opacity) {
            window.opacity = opacity;
        }
    }
}

function watch(window) {
    // Any window moving, appearing or leaving may put one under a translucent
    // one; a window's application may be known only after it appears.
    for (const signal of [
        "frameGeometryChanged", "minimizedChanged", "desktopsChanged", "hiddenChanged",
        "maximizedChanged", "fullScreenChanged", "stackingOrderChanged", "desktopFileNameChanged",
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

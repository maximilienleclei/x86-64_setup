// Only KDE's applications: the others are solid (a game's or a video's dark
// scenes, a web page, would be seen through).
// Their windows (menu bar, tabs, contents) are 80 % opaque over the wallpaper
// only. Maximized (or as large), or with another window under it, one
// is 90 % opaque and what is behind it is blurred. Full screen, or maximized
// over another maximized window, it is solid.
// The panel is 80 % opaque too. While one window is maximized or full screen it
// is as opaque as that window, 90 % or solid; while several are, solid. The
// start menu follows the panel, but has no background, only the blur, where the
// panel is 90 % opaque: over a window, that looked solid. They draw their backgrounds themselves; this
// script tells them which.
// Where KWin can't blur (the macbook keeps the repositories' KWin), all that is
// 90 % opaque is solid instead.
// A window's opacity is that of all of it: the translucent backgrounds effect
// (translucent_backgrounds/) makes its text and icons solid again.
const TRANSLUCENT = 0.8;
const BLUR = String(readConfig("Blur", true)) !== "false";
// KWin's blur effect, as patched here (package/kwin/kwin.patch), blurs what is
// behind windows, panels and popups with an opacity from 0.85 to 1, excluded.
const COVERING = BLUR ? 0.9 : 1;
// For the panel and its popups, whose own background is translucent: too
// little to see, it only has KWin blur what is behind them.
const BLURRED = BLUR ? 0.99 : 1;
// For the panel: the translucent backgrounds effect draws it solid.
const PANEL_SOLID = 0.98;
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

// The start menu, a widget of the panel: its popup has this title (its
// FullRepresentation.qml), and it has settings (frameOpacity and coverOpacity,
// in its main.xml) for how opaque the theme's background, 80 % opaque, and the
// solid one it draws over it are.
const START_MENU = "org.prosume.plasma.kickoffflat";
const START_MENU_TITLE = "x86-64-setup start menu";
const MENU_BLURRED = 0; // in all: only the blur

const PANEL = { translucent: "translucent", blurred: "blurred", solid: "solid" };

function panelState(stack) {
    const allMaximized = stack.filter((window) => window.normalWindow && shown(window) && maximized(window));
    if (allMaximized.length === 0) {
        return PANEL.translucent;
    }
    return allMaximized.length > 1 || windowOpacity(allMaximized[0], stack) === 1 ? PANEL.solid : PANEL.blurred;
}

// The panel is translucent (panel-setup.js); this script turns it "opaque",
// which translucent_panel/ draws 90 % opaque, while a window is maximized,
// where Plasma's own "adaptive" mode would whenever any window touches it.
// A panel Plasma shows on no screen (every screen turned off) is skipped: for one
// whose screen it doesn't have, Plasma 6.8 reads and writes its opacity in an empty
// settings group and crashes (Panel::panelConfig() in shell/scripting/panel.cpp).
let sent = null;

function updatePlasma(state) {
    const frame = state === PANEL.blurred ? MENU_BLURRED / TRANSLUCENT : 1;
    const script = `panels().forEach((panel) => {
        if (Math.max(panel.screen, 0) >= screenCount) {
            return;
        }
        panel.opacity = "${state === PANEL.translucent ? "translucent" : "opaque"}";
        panel.widgets("${START_MENU}").forEach((menu) => {
            menu.currentConfigGroup = ["General"];
            menu.writeConfig("frameOpacity", ${frame});
            menu.writeConfig("coverOpacity", ${state === PANEL.solid ? 1 : 0});
        });
    });`;
    if (script === sent) {
        return;
    }
    sent = script;
    callDBus("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell", "evaluateScript", script);
}

// A shown maximized window below this one in the stacking order.
function maximizedUnder(window, stack) {
    return stack.slice(0, stack.indexOf(window))
        .some((other) => other.normalWindow && shown(other) && maximized(other));
}

function windowOpacity(window, stack) {
    if (window.fullScreen || !isTranslucentApplication(window)
        || (maximized(window) && maximizedUnder(window, stack))) {
        return 1;
    }
    return maximized(window) || windowUnder(window, stack) ? COVERING : TRANSLUCENT;
}

function wantedOpacity(window, stack, state) {
    if (window.dock) {
        return { translucent: 1, blurred: BLURRED, solid: PANEL_SOLID }[state];
    }
    if (window.appletPopup && String(window.caption) === START_MENU_TITLE) {
        return state === PANEL.blurred ? BLURRED : 1;
    }
    if (window.appletPopup) {
        return windowUnder(window, stack) ? BLURRED : 1;
    }
    return windowOpacity(window, stack);
}

// A closed window stays in the stacking order while it fades out, deleted
// (or not yet, gone: the one windowRemoved is for).
function updateAll(gone = null) {
    const stack = workspace.stackingOrder // bottom to top
        .filter((window) => window !== gone && !window.deleted);
    const state = panelState(stack);
    updatePlasma(state);
    for (const window of stack) {
        if (!window.normalWindow && !window.dock && !window.appletPopup) { // dialogs, menus and the like stay solid
            continue;
        }
        const opacity = wantedOpacity(window, stack, state);
        if (window.opacity !== opacity) {
            window.opacity = opacity;
        }
    }
}

function watch(window) {
    // Any window moving, appearing or leaving may put one under a translucent
    // one; its application and title may be known only after it appears.
    for (const signal of [
        "frameGeometryChanged", "minimizedChanged", "desktopsChanged", "hiddenChanged",
        "maximizedChanged", "fullScreenChanged", "stackingOrderChanged", "desktopFileNameChanged", "captionChanged",
    ]) {
        if (window[signal]) {
            window[signal].connect(() => updateAll());
        }
    }
    if (window.dock) { // a new panel, or Plasma just started: it wasn't told yet
        sent = null;
    }
    updateAll();
}

workspace.stackingOrder.forEach(watch);
workspace.windowAdded.connect(watch);
workspace.windowRemoved.connect((window) => updateAll(window));
workspace.windowActivated.connect(() => updateAll());
workspace.currentDesktopChanged.connect(() => updateAll());

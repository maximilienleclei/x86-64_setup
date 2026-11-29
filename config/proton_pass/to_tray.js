// KWin script, loaded at login by x86-64-setup-proton-pass-tray: the first
// Proton Pass window is closed as it appears, which hides Proton Pass to its
// tray icon (closing its window never quits it). Later windows are left alone.
let done = false;

function toTray(window) {
    if (done || window.resourceClass !== "proton-pass") {
        return;
    }
    done = true;
    window.closeWindow();
}

workspace.windowList().forEach(toTray);
workspace.windowAdded.connect(toTray);

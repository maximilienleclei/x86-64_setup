// KWin script, run once per press by x86-64-setup-controller-close (controller_close.py): Home on a
// controller (the Deck's Steam button), with the Digital Play Interface open already, brings it to the
// front, fullscreen: maximized underneath, as the interface's own F11 does, so leaving fullscreen lands
// in maximized.
const INTERFACE = "Digital Play Interface";
const window = workspace.stackingOrder.find((w) => w.normalWindow && w.caption === INTERFACE);
if (window) {
    window.minimized = false;
    window.setMaximize(true, true);
    window.fullScreen = true;
    workspace.activeWindow = window;
}

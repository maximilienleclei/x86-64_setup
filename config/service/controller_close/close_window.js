// KWin script, run once per press by x86-64-setup-controller-close (controller_close.py): Start + Select
// closes the window in front, as Alt+F4 does, but never the Digital Play Interface (nor its dialogs),
// the desktop or a panel: only an ordinary window.
const INTERFACE = "Digital Play Interface";
const window = workspace.activeWindow;
const ofInterface = (w) => w && (w.caption === INTERFACE || ofInterface(w.transientFor));
if (window && window.normalWindow && !ofInterface(window)) {
    window.closeWindow();
}

// A Windows game's window (Wine's, through Proton: its class is the game's exe, or steam_app_<id> when Proton
// knows its Steam app) is made full screen as it
// appears. A game that renders at a size of its own takes the screen's then (DXVK and most engines follow their
// window); one that puts its window back to its size, or keeps it there, is told to the Digital Play Interface
// (over D-Bus, with that size in pixels), which starts it again inside gamescope, scaled to fill the screen,
// from then on (its play/scaled.py).
// Only the windows that stay: a splash screen gone within CHECK_MS is left alone.
const CHECK_MS = 3000;
// Wine's own windows and Steam's: not games
const NOT_GAMES = /^(explorer|steam|steamwebhelper|steamservice|winedevice|services|conhost|rundll32|wineconsole|start|umu|winecfg|regedit)\.exe$/i;
// Games played in their window, which they move, shake or step out of (OneShot), or which sit on the desktop
// beside what is done meanwhile (Rusty's Retirement): their exe, their Steam app
const WINDOWED = /^(oneshot\.exe|steam_app_420530|rusty'?s ?retirement\.exe|steam_app_2666510)$/i;
const SERVICE = "org.x86_64_setup.DigitalPlayInterface";

function isGame(window) {
    const name = String(window.resourceClass);
    return window.normalWindow && !WINDOWED.test(name) && (/^steam_app_\d+$/.test(name) || (/\.exe$/i.test(name) && !NOT_GAMES.test(name)));
}

function fillsScreen(window) {
    const area = workspace.clientArea(KWin.FullScreenArea, window);
    const frame = window.frameGeometry;
    return frame.width >= area.width - 2 && frame.height >= area.height - 2;
}

function check(window) {
    if (!window || window.deleted || fillsScreen(window)) {
        return;
    }
    const scale = window.output ? window.output.scale : 1;
    const frame = window.frameGeometry;
    callDBus(SERVICE, "/GameWindow", "org.x86_64_setup.GameWindow", "TooSmall", String(window.resourceClass),
             Math.round(frame.width * scale), Math.round(frame.height * scale));
}

function handle(window) {
    if (!isGame(window)) {
        return;
    }
    window.fullScreen = true;
    const timer = new QTimer();
    timer.singleShot = true;
    timer.timeout.connect(() => check(window));
    timer.start(CHECK_MS);
}

workspace.windowAdded.connect(handle);
// Those open already (KWin restarted, or the script enabled with a game running)
workspace.windowList().forEach(handle);

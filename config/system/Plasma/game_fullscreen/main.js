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
// Games played in their window: their exe (Wine's window class), their Steam app (Proton's: steam_app_<id>)
const WINDOWED = [
    // They move, shake or step out of their window
    "oneshot.exe", "steam_app_420530",  // OneShot
    // They sit on the desktop, beside what is done meanwhile
    "rusty's retirement.exe", "rustys retirement.exe", "steam_app_2666510",  // Rusty's Retirement
    "cookie clicker.exe", "steam_app_1454400",  // Cookie Clicker
    "clicker heroes.exe", "steam_app_363970",  // Clicker Heroes
    "adventure-capitalist.exe", "steam_app_346900",  // AdVenture Capitalist
    "ngu idle.exe", "steam_app_1147690",  // NGU IDLE
    "legendsofidleon.exe", "steam_app_1476970",  // IdleOn
    // Windows' own, made for a window between other things (Minesweeper's is the board's size)
    "winmine.exe", "minesweeper.exe",  // Minesweeper
    "sol.exe", "solitaire.exe",  // Microsoft Solitaire
    "pinball.exe",  // 3D Pinball
    // Not a game: an editor, beside its references
    "aseprite.exe", "steam_app_431730",  // Aseprite
];
const SERVICE = "org.x86_64_setup.DigitalPlayInterface";

function isGame(window) {
    const name = String(window.resourceClass);
    return window.normalWindow && !WINDOWED.includes(name.toLowerCase()) && (/^steam_app_\d+$/.test(name) || (/\.exe$/i.test(name) && !NOT_GAMES.test(name)));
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

// Every window opened and closed, told to the interface with its process (a game's or not is the interface's to
// say: its process under the game's): a game whose windows are all closed, none back, is ended there (what it
// left running, a crash reporter, would keep it playing)
function opened(window) {
    if (window.normalWindow) {
        callDBus(SERVICE, "/GameWindow", "org.x86_64_setup.GameWindow", "WindowOpened", String(window.internalId),
                 window.pid);
    }
}

function closed(window) {
    callDBus(SERVICE, "/GameWindow", "org.x86_64_setup.GameWindow", "WindowClosed", String(window.internalId));
}

workspace.windowAdded.connect(handle);
workspace.windowAdded.connect(opened);
workspace.windowRemoved.connect(closed);
// Those open already (KWin restarted, or the script enabled with a game running)
workspace.windowList().forEach(handle);
workspace.windowList().forEach(opened);

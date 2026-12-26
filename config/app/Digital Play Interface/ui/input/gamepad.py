"""SDL2-based gamepad controller for UI navigation."""

import logging
import math
import os
import threading
from enum import Enum, auto

from PyQt6.QtCore import QObject, QThread, pyqtSignal

log = logging.getLogger("ui.input.gamepad")

# The system's SDL (sdl2-compat, on SDL 3), not the one pysdl2-dll bundles (in a venv made before it left
# requirements.txt): that one saw no controller at all on the Steam Deck, its own or a Joy-Con
os.environ.setdefault("PYSDL2_DLL_PATH", "system")

try:
    import sdl2
    SDL2_AVAILABLE = True
except ImportError:
    SDL2_AVAILABLE = False
    log.warning("PySDL2 not installed. Controller support disabled.")


class GamepadAction(Enum):
    """Navigation actions from gamepad input."""
    UP = auto()
    DOWN = auto()
    LEFT = auto()
    RIGHT = auto()
    SELECT = auto()      # A / Cross
    BACK = auto()        # B / Circle
    SHOULDER_L = auto()  # LB / L1
    SHOULDER_R = auto()  # RB / R1


AXIS_THRESHOLD = 16000
TRIGGER_THRESHOLD = 16000  # A trigger pulled this far is a press (its glyph shows)
# Holding a direction: one step on press, then (after REPEAT_DELAY_INITIAL) one per
# REPEAT_DELAY. (The keyboard uses the same timing, see ui/input/navigation.py.)
REPEAT_DELAY = 100
REPEAT_DELAY_INITIAL = 300

# The players whose controller moves through the interface; the others' presses only show (ControllerBar), and
# their d-pad or left stick walks their label about (walked)
NAVIGATING_PLAYERS = (1,)
WALK_DEADZONE = 0.25  # The left stick pushed less than this far (of its reach): the d-pad's direction instead
WALK_STEPS = 10  # The stick's direction sent in tenths: not again for every small move of it
# The Steam Deck's own controls (USB vendor, product): a controller only while no other is connected (they're
# closed when one connects, as if unplugged, and opened again when the last one goes)
BUILT_IN = (0x28DE, 0x1205)
# A pair of Joy-Cons x86-64_setup's config/system/controllers/joycon_pairs.py makes one controller, for the games
# (USB vendor, product: joycond's): not one here, where SDL pairs the Joy-Cons itself
JOYCON_PAIR = (0x057E, 0x2008)


class Players:
    """Which player each controller is (by its SDL instance id): the next number when it connects; a player who
    unplugs leaves no gap, the ones after it move up (P3 becomes P2)."""

    def __init__(self):
        self._of: dict[int, int] = {}

    def add(self, controller: int) -> int:
        if controller not in self._of:
            taken = set(self._of.values())
            self._of[controller] = next(n for n in range(1, len(taken) + 2) if n not in taken)
        return self._of[controller]

    def remove(self, controller: int):
        self._of.pop(controller, None)
        self.reorder([])

    def player(self, controller: int) -> int | None:
        return self._of.get(controller)

    def reorder(self, controllers: list[int]):
        """The players numbered anew: the controllers given are P1, P2, ... in that order; any other connected one
        after them, in the order it was."""
        known = [c for c in controllers if c in self._of]
        rest = sorted((c for c in self._of if c not in known), key=self._of.get)
        self._of = {c: n for n, c in enumerate(known + rest, 1)}


# Its glyphs (ControllerBar): PlayStation's shapes, a Nintendo controller's letters, else Xbox's (a Steam Deck too)
KIND_XBOX, KIND_PLAYSTATION, KIND_NINTENDO = "xbox", "playstation", "nintendo"


def _kind(controller) -> str:
    sdl_type = sdl2.SDL_GameControllerGetType(controller)
    if sdl_type in (sdl2.SDL_CONTROLLER_TYPE_PS3, sdl2.SDL_CONTROLLER_TYPE_PS4, sdl2.SDL_CONTROLLER_TYPE_PS5):
        return KIND_PLAYSTATION
    nintendo = [getattr(sdl2, name) for name in (
        "SDL_CONTROLLER_TYPE_NINTENDO_SWITCH_PRO", "SDL_CONTROLLER_TYPE_NINTENDO_SWITCH_JOYCON_LEFT",
        "SDL_CONTROLLER_TYPE_NINTENDO_SWITCH_JOYCON_RIGHT", "SDL_CONTROLLER_TYPE_NINTENDO_SWITCH_JOYCON_PAIR")
        if hasattr(sdl2, name)]
    return KIND_NINTENDO if sdl_type in nintendo else KIND_XBOX


class _Pad:
    """One open controller: its player, glyphs, and what of it is held (directions repeat while held)."""

    def __init__(self, handle, player: int, kind: str, path: str = ""):
        self.handle = handle
        self.player = player
        self.kind = kind
        self.path = path  # Its device, as SDL names it (play.controller_order passes it on to the games)
        self.axes: dict[int, int] = {}
        self.dpad: dict[int, bool] = {}
        self.held: GamepadAction | None = None
        self.held_since = 0
        self.last_repeat = 0
        self.combo = 0  # How many of TO_P1_COMBO's presses it has made in a row
        self.instance: int | None = None  # Its SDL instance id
        self.walk = (0.0, 0.0)  # The direction it walks its label in (walked), as last sent
        self.aim = (0.0, 0.0)  # Where its right stick turns its label (aimed), as last sent
        self.shoulders: set[int] = set()  # Its shoulder buttons held (both: dashed)
        self.built_in = False  # The Steam Deck's own controls (BUILT_IN)


class GamepadReader(QThread):
    """Background thread that reads every controller: all of them show their presses (button_pressed), only
    NAVIGATING_PLAYERS' move through the interface (action_triggered)."""

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()
    controller_connected = pyqtSignal(str)
    controller_disconnected = pyqtSignal()
    players_changed = pyqtSignal(list)  # [(player, kind, controller, device)], by player (controller: its SDL
    # instance id; device: its device as SDL names it)
    button_pressed = pyqtSignal(int, str)  # player, button (ControllerBar's names: "A", "UP", "LB", "LT", "START"...)
    battery_changed = pyqtSignal(int, str)  # controller, its charge: BATTERY_LEVELS' (SDL says when it changes)
    walked = pyqtSignal(int, float, float)  # controller, the direction a player not navigating walks its label in
    # (x, y: -1 .. 1, down positive; 0, 0: it stands), each time it changes
    aimed = pyqtSignal(int, float, float)  # controller, where such a player's right stick points (its label faces
    # and leans that way; 0, 0: let go), each time it changes
    kicked = pyqtSignal(int)  # controller: such a player pulled both triggers (its label kicks)
    dashed = pyqtSignal(int)  # controller: such a player pressed both shoulder buttons (its label dashes forward)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._pads: dict[int, _Pad] = {}  # SDL instance id -> its controller
        self._players = Players()

    def run(self):
        if not SDL2_AVAILABLE:
            return

        if sdl2.SDL_Init(sdl2.SDL_INIT_GAMECONTROLLER) != 0:
            log.error(f"SDL2 init failed: {sdl2.SDL_GetError()}")
            return

        self._stop_event.clear()
        for i in range(sdl2.SDL_NumJoysticks()):
            self._open(i)

        event = sdl2.SDL_Event()
        while not self._stop_event.is_set():
            while sdl2.SDL_PollEvent(event):
                self._handle_event(event)
            for pad in self._pads.values():
                self._handle_repeat(pad)
            sdl2.SDL_Delay(16)

        for pad in self._pads.values():
            sdl2.SDL_GameControllerClose(pad.handle)
        sdl2.SDL_Quit()

    def stop(self):
        self._stop_event.set()
        self.wait(1000)

    def _open(self, device_index: int):
        """A controller plugged in (or there at the start; SDL says so again for each, once): it opens as the
        lowest player number free."""
        if not sdl2.SDL_IsGameController(device_index):
            return
        instance = sdl2.SDL_JoystickGetDeviceInstanceID(device_index)
        if instance in self._pads:
            return
        if self._ids(device_index) == JOYCON_PAIR and self._device_path(device_index).startswith("/dev/input/"):
            return  # The service's pair of Joy-Cons: SDL's own pair of them is the controller
        built_in = self._built_in(device_index)
        if built_in and self._pads:
            return  # Another controller is there: the Deck's own controls aren't one
        handle = sdl2.SDL_GameControllerOpen(device_index)
        if not handle:
            return
        if not built_in:
            for other in [i for i, pad in self._pads.items() if pad.built_in]:
                log.info("Another controller: the Steam Deck's own controls aren't one now")
                self._close(other)
        player = self._players.add(instance)
        sdl2.SDL_GameControllerSetPlayerIndex(handle, player - 1)  # Its lights say so, on those that have them
        path = sdl2.SDL_GameControllerPath(handle)
        self._pads[instance] = _Pad(handle, player, _kind(handle), path.decode() if path else "")
        self._pads[instance].instance = instance
        self._pads[instance].built_in = built_in
        name = sdl2.SDL_GameControllerName(handle)
        name_str = name.decode("utf-8") if name else "Unknown"
        log.info(f"Controller connected: {name_str} (P{player})")
        self.controller_connected.emit(name_str)
        self._players_changed()
        self._battery_changed(instance, sdl2.SDL_JoystickCurrentPowerLevel(sdl2.SDL_GameControllerGetJoystick(handle)))

    def _close(self, instance: int):
        pad = self._pads.pop(instance, None)
        if pad is None:
            return
        sdl2.SDL_GameControllerClose(pad.handle)
        self._players.remove(instance)
        log.info(f"Controller disconnected (P{pad.player})")
        if pad.held:
            self.direction_released.emit()
        self.controller_disconnected.emit()
        self._renumber()
        if not self._pads and not pad.built_in:
            self._open_built_in()

    @staticmethod
    def _ids(device_index: int) -> tuple[int, int]:
        return sdl2.SDL_JoystickGetDeviceVendor(device_index), sdl2.SDL_JoystickGetDeviceProduct(device_index)

    @staticmethod
    def _device_path(device_index: int) -> str:
        path = sdl2.SDL_JoystickPathForIndex(device_index)
        return path.decode() if path else ""

    def _built_in(self, device_index: int) -> bool:
        return self._ids(device_index) == BUILT_IN

    def _open_built_in(self):
        """The last other controller gone: the Deck's own controls are one again (P1)."""
        for i in range(sdl2.SDL_NumJoysticks()):
            if self._built_in(i):
                self._open(i)

    def _renumber(self):
        """Each pad given its player anew (Players): its lights, what it held and the ControllerBar follow."""
        for instance, pad in self._pads.items():
            if pad.held and self._players.player(instance) not in NAVIGATING_PLAYERS:
                pad.held = None  # No longer navigating: what it held lets go
                self.direction_released.emit()
            if pad.player == self._players.player(instance):
                continue
            pad.player = self._players.player(instance)
            sdl2.SDL_GameControllerSetPlayerIndex(pad.handle, pad.player - 1)
        log.info("Players: " + ", ".join(f"P{pad.player}" for pad in self._pads.values()))
        self._players_changed()

    def _battery_changed(self, instance: int, level: int):
        self.battery_changed.emit(instance, BATTERY_LEVELS.get(level, "unknown"))

    def _players_changed(self):
        self.players_changed.emit(sorted((pad.player, pad.kind, instance, pad.path)
                                         for instance, pad in self._pads.items()))

    def _handle_event(self, event):
        if event.type == sdl2.SDL_CONTROLLERDEVICEADDED:
            self._open(event.cdevice.which)  # (A device index)
        elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED:
            self._close(event.cdevice.which)  # (An instance id)
        elif event.type in (sdl2.SDL_CONTROLLERBUTTONDOWN, sdl2.SDL_CONTROLLERBUTTONUP):
            pad = self._pads.get(event.cbutton.which)
            if pad is not None:
                self._handle_button(pad, event.cbutton.button, event.type == sdl2.SDL_CONTROLLERBUTTONDOWN)
        elif event.type == sdl2.SDL_JOYBATTERYUPDATED:
            if event.jbattery.which in self._pads:
                self._battery_changed(event.jbattery.which, event.jbattery.level)
        elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
            pad = self._pads.get(event.caxis.which)
            if pad is not None:
                self._handle_axis(pad, event.caxis.axis, event.caxis.value)

    def _navigates(self, pad: _Pad) -> bool:
        return pad.player in NAVIGATING_PLAYERS

    def _handle_button(self, pad: _Pad, button: int, pressed: bool):
        if pressed and button in _BUTTON_NAMES:
            self.button_pressed.emit(pad.player, _BUTTON_NAMES[button])
        if pressed:
            self._follow_combo(pad, button)
        if button in _DPAD_WALK:
            pad.dpad[button] = pressed
            self._walk(pad)
        if button in _SHOULDERS:
            if not pressed:
                pad.shoulders.discard(button)
            elif button not in pad.shoulders:
                pad.shoulders.add(button)
                if len(pad.shoulders) == 2 and not self._navigates(pad):
                    self.dashed.emit(pad.instance)
        if not self._navigates(pad) or button not in _BUTTON_ACTIONS:
            return
        action, is_directional = _BUTTON_ACTIONS[button]
        if is_directional:
            if pressed:
                self.action_triggered.emit(action)
                pad.held = action
                pad.held_since = sdl2.SDL_GetTicks()
                pad.last_repeat = pad.held_since
            else:
                self._update_held_state(pad)
        elif pressed:
            self.action_triggered.emit(action)

    def _walk(self, pad: _Pad):
        """A player not navigating: the direction its left stick points (pushed past WALK_DEADZONE), else its
        d-pad's; walked when it changes."""
        if self._navigates(pad):
            return
        x = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_LEFTX, 0) / 32767
        y = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_LEFTY, 0) / 32767
        if math.hypot(x, y) < WALK_DEADZONE:
            held = {d for d, down in pad.dpad.items() if down}
            x = (sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT in held) - (sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT in held)
            y = (sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN in held) - (sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP in held)
        length = math.hypot(x, y)
        if length > 1:
            x, y = x / length, y / length
        walk = (round(x * WALK_STEPS) / WALK_STEPS, round(y * WALK_STEPS) / WALK_STEPS)
        if walk != pad.walk:
            pad.walk = walk
            self.walked.emit(pad.instance, *walk)

    def _aim(self, pad: _Pad):
        """A player not navigating: where its right stick points (pushed past WALK_DEADZONE; else 0, 0); aimed
        when it changes."""
        if self._navigates(pad):
            return
        x = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_RIGHTX, 0) / 32767
        y = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_RIGHTY, 0) / 32767
        length = math.hypot(x, y)
        if length < WALK_DEADZONE:
            x = y = 0.0
        elif length > 1:
            x, y = x / length, y / length
        aim = (round(x * WALK_STEPS) / WALK_STEPS, round(y * WALK_STEPS) / WALK_STEPS)
        if aim != pad.aim:
            pad.aim = aim
            self.aimed.emit(pad.instance, *aim)

    def _follow_combo(self, pad: _Pad, button: int):
        """TO_P1_COMBO's presses in a row, any other button starting over: that controller is P1, P1 takes
        its place."""
        if button == TO_P1_COMBO[pad.combo]:
            pad.combo += 1
        else:
            pad.combo = 1 if button == TO_P1_COMBO[0] else 0
        if pad.combo < len(TO_P1_COMBO):
            return
        pad.combo = 0
        if pad.player == 1:
            return
        order = sorted(self._pads, key=lambda instance: self._pads[instance].player)
        mine = next(instance for instance in order if self._pads[instance] is pad)
        i = order.index(mine)
        order[0], order[i] = order[i], order[0]
        log.info(f"P{pad.player} is P1 now (its combo)")
        self._players.reorder(order)
        self._renumber()

    def _handle_axis(self, pad: _Pad, axis: int, value: int):
        prev_state = pad.axes.get(axis, 0)
        pad.axes[axis] = value

        if axis in _TRIGGER_NAMES:
            if value >= TRIGGER_THRESHOLD > prev_state:
                self.button_pressed.emit(pad.player, _TRIGGER_NAMES[axis])
                other = next(a for a in _TRIGGER_NAMES if a != axis)
                if pad.axes.get(other, 0) >= TRIGGER_THRESHOLD and not self._navigates(pad):
                    self.kicked.emit(pad.instance)  # The second of the two pulled
            return
        was_active = abs(prev_state) >= AXIS_THRESHOLD
        is_active = abs(value) >= AXIS_THRESHOLD
        if is_active and not was_active and axis in _STICK_NAMES:
            self.button_pressed.emit(pad.player, _STICK_NAMES[axis])
        if axis in (sdl2.SDL_CONTROLLER_AXIS_LEFTX, sdl2.SDL_CONTROLLER_AXIS_LEFTY):
            self._walk(pad)
        elif axis in (sdl2.SDL_CONTROLLER_AXIS_RIGHTX, sdl2.SDL_CONTROLLER_AXIS_RIGHTY):
            self._aim(pad)
        if not self._navigates(pad) or axis not in (sdl2.SDL_CONTROLLER_AXIS_LEFTY, sdl2.SDL_CONTROLLER_AXIS_LEFTX):
            return

        action = None
        if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
            if value < -AXIS_THRESHOLD:
                action = GamepadAction.UP
            elif value > AXIS_THRESHOLD:
                action = GamepadAction.DOWN
        elif axis == sdl2.SDL_CONTROLLER_AXIS_LEFTX:
            if value < -AXIS_THRESHOLD:
                action = GamepadAction.LEFT
            elif value > AXIS_THRESHOLD:
                action = GamepadAction.RIGHT

        if action and is_active and not was_active:
            self.action_triggered.emit(action)
            pad.held = action
            pad.held_since = sdl2.SDL_GetTicks()
            pad.last_repeat = pad.held_since
        elif was_active and not is_active:
            self._update_held_state(pad)

    def _update_held_state(self, pad: _Pad):
        for btn, (action, is_directional) in _BUTTON_ACTIONS.items():
            if is_directional and pad.dpad.get(btn):
                pad.held = action
                return

        y = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_LEFTY, 0)
        x = pad.axes.get(sdl2.SDL_CONTROLLER_AXIS_LEFTX, 0)
        prev = pad.held
        if y < -AXIS_THRESHOLD:
            pad.held = GamepadAction.UP
        elif y > AXIS_THRESHOLD:
            pad.held = GamepadAction.DOWN
        elif x < -AXIS_THRESHOLD:
            pad.held = GamepadAction.LEFT
        elif x > AXIS_THRESHOLD:
            pad.held = GamepadAction.RIGHT
        else:
            pad.held = None
            if prev:
                self.direction_released.emit()

    def _handle_repeat(self, pad: _Pad):
        if not pad.held:
            return
        now = sdl2.SDL_GetTicks()
        if now - pad.held_since >= REPEAT_DELAY_INITIAL:
            if now - pad.last_repeat >= REPEAT_DELAY:
                self.action_triggered.emit(pad.held)
                pad.last_repeat = now


if SDL2_AVAILABLE:
    # SDL's charge levels, by name (a wired controller charges, or has no battery)
    BATTERY_LEVELS = {
        sdl2.SDL_JOYSTICK_POWER_EMPTY: "empty", sdl2.SDL_JOYSTICK_POWER_LOW: "low",
        sdl2.SDL_JOYSTICK_POWER_MEDIUM: "medium", sdl2.SDL_JOYSTICK_POWER_FULL: "full",
        sdl2.SDL_JOYSTICK_POWER_WIRED: "wired",
    }
    # A button -> (its action, a direction: repeats while held)
    _BUTTON_ACTIONS = {
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: (GamepadAction.UP, True),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: (GamepadAction.DOWN, True),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: (GamepadAction.LEFT, True),
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: (GamepadAction.RIGHT, True),
        sdl2.SDL_CONTROLLER_BUTTON_A: (GamepadAction.SELECT, False),
        sdl2.SDL_CONTROLLER_BUTTON_B: (GamepadAction.BACK, False),
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: (GamepadAction.SHOULDER_L, False),
        sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: (GamepadAction.SHOULDER_R, False),
    }
    # Every button's glyph name (by its place: SDL's A is the bottom face button, whatever it's labelled)
    _BUTTON_NAMES = {
        sdl2.SDL_CONTROLLER_BUTTON_A: "A", sdl2.SDL_CONTROLLER_BUTTON_B: "B",
        sdl2.SDL_CONTROLLER_BUTTON_X: "X", sdl2.SDL_CONTROLLER_BUTTON_Y: "Y",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: "UP", sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: "DOWN",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: "LEFT", sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: "RIGHT",
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: "LB", sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: "RB",
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK: "LS", sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK: "RS",
        sdl2.SDL_CONTROLLER_BUTTON_START: "START", sdl2.SDL_CONTROLLER_BUTTON_BACK: "BACK",
        sdl2.SDL_CONTROLLER_BUTTON_GUIDE: "GUIDE", sdl2.SDL_CONTROLLER_BUTTON_MISC1: "SHARE",
        sdl2.SDL_CONTROLLER_BUTTON_TOUCHPAD: "TOUCHPAD",
    }
    # The presses that make a controller P1 (by place, as _BUTTON_NAMES): the face buttons top, bottom, left,
    # right, three times over; P1 takes its place
    TO_P1_COMBO = (
        sdl2.SDL_CONTROLLER_BUTTON_Y, sdl2.SDL_CONTROLLER_BUTTON_A,
        sdl2.SDL_CONTROLLER_BUTTON_X, sdl2.SDL_CONTROLLER_BUTTON_B,
    ) * 3
    _SHOULDERS = (sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER, sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER)
    _DPAD_WALK = (sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP, sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN,
                  sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT, sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT)
    _TRIGGER_NAMES = {sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT: "LT", sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT: "RT"}
    _STICK_NAMES = {sdl2.SDL_CONTROLLER_AXIS_LEFTX: "LS", sdl2.SDL_CONTROLLER_AXIS_LEFTY: "LS",
                    sdl2.SDL_CONTROLLER_AXIS_RIGHTX: "RS", sdl2.SDL_CONTROLLER_AXIS_RIGHTY: "RS"}


class GamepadManager(QObject):
    """Manages gamepad input."""

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()
    controller_status_changed = pyqtSignal(bool, str)
    players_changed = pyqtSignal(list)  # GamepadReader's
    button_pressed = pyqtSignal(int, str)
    battery_changed = pyqtSignal(int, str)
    walked = pyqtSignal(int, float, float)
    aimed = pyqtSignal(int, float, float)
    kicked = pyqtSignal(int)
    dashed = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._reader = None
        self._enabled = False

    def start(self):
        if not SDL2_AVAILABLE:
            return False
        if self._reader and self._reader.isRunning():
            return True

        self._reader = GamepadReader()
        self._reader.action_triggered.connect(self.action_triggered)
        self._reader.direction_released.connect(self.direction_released)
        self._reader.players_changed.connect(self.players_changed)
        self._reader.button_pressed.connect(self.button_pressed)
        self._reader.battery_changed.connect(self.battery_changed)
        self._reader.walked.connect(self.walked)
        self._reader.aimed.connect(self.aimed)
        self._reader.kicked.connect(self.kicked)
        self._reader.dashed.connect(self.dashed)
        self._reader.controller_connected.connect(lambda n: self.controller_status_changed.emit(True, n))
        self._reader.controller_disconnected.connect(lambda: self.controller_status_changed.emit(False, ""))
        self._reader.start()
        self._enabled = True
        return True

    def stop(self):
        if self._reader:
            self._reader.stop()
            self._reader = None
        self._enabled = False

    @property
    def is_enabled(self) -> bool:
        return self._enabled and self._reader is not None and self._reader.isRunning()

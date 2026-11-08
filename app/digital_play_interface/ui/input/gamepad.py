"""SDL2-based gamepad controller for UI navigation."""

import logging
import threading
from enum import Enum, auto

from PyQt6.QtCore import QObject, QThread, pyqtSignal

log = logging.getLogger("ui.input.gamepad")

try:
    import sdl2
    import sdl2.ext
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
    QUIT = auto()        # Back + Start (combo)


AXIS_THRESHOLD = 16000
# Holding a direction: one step on press, then one per REPEAT_DELAY. The first
# repeat waits only slightly longer, enough that a normal tap moves one step but
# too short to notice as a pause. (The keyboard uses the same timing, see
# ui/input/navigation.py.)
REPEAT_DELAY = 100
REPEAT_DELAY_INITIAL = 150


class GamepadReader(QThread):
    """Background thread that reads gamepad input."""

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()
    controller_connected = pyqtSignal(str)
    controller_disconnected = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._controller = None
        self._axis_states = {}
        self._dpad_states = {}
        self._held_action = None
        self._held_since = 0
        self._last_repeat = 0
        self._back_held = False
        self._start_held = False

    def run(self):
        if not SDL2_AVAILABLE:
            return

        if sdl2.SDL_Init(sdl2.SDL_INIT_GAMECONTROLLER) != 0:
            log.error(f"SDL2 init failed: {sdl2.SDL_GetError()}")
            return

        self._stop_event.clear()
        self._find_controller()

        event = sdl2.SDL_Event()
        while not self._stop_event.is_set():
            while sdl2.SDL_PollEvent(event):
                self._handle_event(event)
            self._handle_repeat()
            sdl2.SDL_Delay(16)

        if self._controller:
            sdl2.SDL_GameControllerClose(self._controller)
        sdl2.SDL_Quit()

    def stop(self):
        self._stop_event.set()
        self.wait(1000)

    def _find_controller(self):
        for i in range(sdl2.SDL_NumJoysticks()):
            if sdl2.SDL_IsGameController(i):
                self._controller = sdl2.SDL_GameControllerOpen(i)
                if self._controller:
                    name = sdl2.SDL_GameControllerName(self._controller)
                    name_str = name.decode('utf-8') if name else "Unknown"
                    log.info(f"Controller connected: {name_str}")
                    self.controller_connected.emit(name_str)
                    return

    def _handle_event(self, event):
        if event.type == sdl2.SDL_CONTROLLERDEVICEADDED:
            if not self._controller:
                self._find_controller()
        elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED:
            if self._controller:
                sdl2.SDL_GameControllerClose(self._controller)
                self._controller = None
                self.controller_disconnected.emit()
                self._find_controller()
        elif event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
            self._handle_button(event.cbutton.button, True)
        elif event.type == sdl2.SDL_CONTROLLERBUTTONUP:
            self._handle_button(event.cbutton.button, False)
        elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
            self._handle_axis(event.caxis.axis, event.caxis.value)

    def _handle_button(self, button: int, pressed: bool):
        # Track Back+Start combo for quit
        if button == sdl2.SDL_CONTROLLER_BUTTON_BACK:
            self._back_held = pressed
            if pressed and self._start_held:
                self.action_triggered.emit(GamepadAction.QUIT)
                return
        elif button == sdl2.SDL_CONTROLLER_BUTTON_START:
            self._start_held = pressed
            if pressed and self._back_held:
                self.action_triggered.emit(GamepadAction.QUIT)
                return

        action = None
        is_directional = False

        button_map = {
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: (GamepadAction.UP, True),
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: (GamepadAction.DOWN, True),
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: (GamepadAction.LEFT, True),
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: (GamepadAction.RIGHT, True),
            sdl2.SDL_CONTROLLER_BUTTON_A: (GamepadAction.SELECT, False),
            sdl2.SDL_CONTROLLER_BUTTON_B: (GamepadAction.BACK, False),
            sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: (GamepadAction.SHOULDER_L, False),
            sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: (GamepadAction.SHOULDER_R, False),
        }

        if button in button_map:
            action, is_directional = button_map[button]

        if not action:
            return

        if is_directional:
            self._dpad_states[button] = pressed
            if pressed:
                self.action_triggered.emit(action)
                self._held_action = action
                self._held_since = sdl2.SDL_GetTicks()
                self._last_repeat = self._held_since
            else:
                self._update_held_state()
        elif pressed:
            self.action_triggered.emit(action)

    def _handle_axis(self, axis: int, value: int):
        prev_state = self._axis_states.get(axis, 0)
        self._axis_states[axis] = value

        if axis not in (sdl2.SDL_CONTROLLER_AXIS_LEFTY, sdl2.SDL_CONTROLLER_AXIS_LEFTX):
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

        was_active = abs(prev_state) >= AXIS_THRESHOLD
        is_active = abs(value) >= AXIS_THRESHOLD

        if action and is_active and not was_active:
            self.action_triggered.emit(action)
            self._held_action = action
            self._held_since = sdl2.SDL_GetTicks()
            self._last_repeat = self._held_since
        elif was_active and not is_active:
            self._update_held_state()

    def _update_held_state(self):
        # Check d-pad
        dpad_map = {
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: GamepadAction.UP,
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: GamepadAction.DOWN,
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: GamepadAction.LEFT,
            sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: GamepadAction.RIGHT,
        }
        for btn, action in dpad_map.items():
            if self._dpad_states.get(btn):
                self._held_action = action
                return

        # Check analog
        y = self._axis_states.get(sdl2.SDL_CONTROLLER_AXIS_LEFTY, 0)
        x = self._axis_states.get(sdl2.SDL_CONTROLLER_AXIS_LEFTX, 0)

        prev = self._held_action
        if y < -AXIS_THRESHOLD:
            self._held_action = GamepadAction.UP
        elif y > AXIS_THRESHOLD:
            self._held_action = GamepadAction.DOWN
        elif x < -AXIS_THRESHOLD:
            self._held_action = GamepadAction.LEFT
        elif x > AXIS_THRESHOLD:
            self._held_action = GamepadAction.RIGHT
        else:
            self._held_action = None
            if prev:
                self.direction_released.emit()

    def _handle_repeat(self):
        if not self._held_action:
            return
        now = sdl2.SDL_GetTicks()
        if now - self._held_since >= REPEAT_DELAY_INITIAL:
            if now - self._last_repeat >= REPEAT_DELAY:
                self.action_triggered.emit(self._held_action)
                self._last_repeat = now


class GamepadManager(QObject):
    """Manages gamepad input."""

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()
    controller_status_changed = pyqtSignal(bool, str)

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

"""SDL2-based gamepad controller for UI navigation.

Reads controller input and emits Qt signals for navigation actions.
Uses SDL2's GameController API for universal controller support.
"""

import logging
from enum import Enum, auto

from PyQt6.QtCore import QObject, QThread, pyqtSignal

log = logging.getLogger("launcher.gamepad")

# Try to import SDL2
try:
    import sdl2
    import sdl2.ext
    SDL2_AVAILABLE = True
except ImportError:
    SDL2_AVAILABLE = False
    log.warning("PySDL2 not installed. Controller support disabled. Install with: pip install pysdl2 pysdl2-dll")


class GamepadAction(Enum):
    """Navigation actions from gamepad input."""
    UP = auto()
    DOWN = auto()
    LEFT = auto()
    RIGHT = auto()
    SELECT = auto()      # A / Cross - confirm selection
    BACK = auto()        # B / Circle - go back
    START = auto()       # Start - launch game / open menu
    SHOULDER_L = auto()  # LB / L1 - previous panel
    SHOULDER_R = auto()  # RB / R1 - next panel


# Axis threshold for d-pad/stick navigation (0-32767 range)
AXIS_THRESHOLD = 16000
# Repeat delay for held directions (ms)
REPEAT_DELAY_INITIAL = 400
REPEAT_DELAY = 100


class GamepadReader(QThread):
    """Background thread that reads gamepad input and emits navigation signals.

    Signals:
        action_triggered(GamepadAction): Emitted when a navigation action occurs.
        controller_connected(str): Emitted when a controller is connected (with name).
        controller_disconnected(): Emitted when the controller is disconnected.
    """

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()  # Emitted when no direction is held
    controller_connected = pyqtSignal(str)
    controller_disconnected = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = False
        self._controller = None
        self._axis_states = {}  # Track axis states for repeat handling
        self._button_states = {}  # Track button states (True if held)
        self._dpad_states = {}  # Track d-pad button states
        # Key repeat tracking
        self._held_action = None  # Currently held directional action
        self._held_since = 0  # Timestamp when action started being held
        self._last_repeat = 0  # Timestamp of last repeat emission

    def run(self):
        """Main loop - poll SDL2 for controller events."""
        if not SDL2_AVAILABLE:
            log.error("SDL2 not available, gamepad thread exiting")
            return

        # Initialize SDL2 with gamecontroller subsystem
        if sdl2.SDL_Init(sdl2.SDL_INIT_GAMECONTROLLER) != 0:
            log.error(f"SDL2 init failed: {sdl2.SDL_GetError()}")
            return

        log.info("SDL2 initialized, looking for controllers")
        self._running = True

        # Try to open first available controller
        self._find_controller()

        event = sdl2.SDL_Event()
        while self._running:
            while sdl2.SDL_PollEvent(event):
                self._handle_event(event)

            # Handle key repeat for held directions
            self._handle_repeat()

            # Small sleep to avoid busy-waiting
            sdl2.SDL_Delay(16)  # ~60 Hz polling

        # Cleanup
        if self._controller:
            sdl2.SDL_GameControllerClose(self._controller)
        sdl2.SDL_Quit()
        log.info("Gamepad thread stopped")

    def _handle_repeat(self):
        """Handle key repeat for held directional inputs."""
        if not self._held_action:
            return

        now = sdl2.SDL_GetTicks()
        held_duration = now - self._held_since

        # Check if we should emit a repeat
        if held_duration >= REPEAT_DELAY_INITIAL:
            time_since_repeat = now - self._last_repeat
            if time_since_repeat >= REPEAT_DELAY:
                self.action_triggered.emit(self._held_action)
                self._last_repeat = now

    def stop(self):
        """Stop the gamepad reader thread."""
        self._running = False
        self.wait(1000)  # Wait up to 1 second for thread to finish

    def _find_controller(self):
        """Find and open first available game controller."""
        num_joysticks = sdl2.SDL_NumJoysticks()
        log.debug(f"Found {num_joysticks} joystick(s)")

        for i in range(num_joysticks):
            if sdl2.SDL_IsGameController(i):
                self._controller = sdl2.SDL_GameControllerOpen(i)
                if self._controller:
                    name = sdl2.SDL_GameControllerName(self._controller)
                    name_str = name.decode('utf-8') if name else "Unknown Controller"
                    log.info(f"Controller connected: {name_str}")
                    self.controller_connected.emit(name_str)
                    return

        log.debug("No game controller found")

    def _handle_event(self, event):
        """Handle SDL2 event."""
        if event.type == sdl2.SDL_CONTROLLERDEVICEADDED:
            if not self._controller:
                self._find_controller()

        elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED:
            if self._controller:
                sdl2.SDL_GameControllerClose(self._controller)
                self._controller = None
                log.info("Controller disconnected")
                self.controller_disconnected.emit()
                # Try to find another controller
                self._find_controller()

        elif event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
            self._handle_button(event.cbutton.button, True)

        elif event.type == sdl2.SDL_CONTROLLERBUTTONUP:
            self._handle_button(event.cbutton.button, False)

        elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
            self._handle_axis(event.caxis.axis, event.caxis.value)

    def _handle_button(self, button: int, pressed: bool):
        """Handle button press/release."""
        action = None
        is_directional = False

        # D-pad (supports repeat)
        if button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP:
            action = GamepadAction.UP
            is_directional = True
        elif button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN:
            action = GamepadAction.DOWN
            is_directional = True
        elif button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT:
            action = GamepadAction.LEFT
            is_directional = True
        elif button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT:
            action = GamepadAction.RIGHT
            is_directional = True
        # Face buttons (no repeat)
        elif button == sdl2.SDL_CONTROLLER_BUTTON_A:
            action = GamepadAction.SELECT
        elif button == sdl2.SDL_CONTROLLER_BUTTON_B:
            action = GamepadAction.BACK
        elif button == sdl2.SDL_CONTROLLER_BUTTON_START:
            action = GamepadAction.START
        # Shoulders (no repeat)
        elif button == sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER:
            action = GamepadAction.SHOULDER_L
        elif button == sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER:
            action = GamepadAction.SHOULDER_R

        if not action:
            return

        # Track d-pad state for repeat
        if is_directional:
            self._dpad_states[button] = pressed
            if pressed:
                # Start holding
                log.debug(f"Button action: {action.name}")
                self.action_triggered.emit(action)
                self._held_action = action
                self._held_since = sdl2.SDL_GetTicks()
                self._last_repeat = self._held_since
            else:
                # Released - check if any other d-pad is still held
                self._update_held_from_dpad()
        elif pressed:
            # Non-directional buttons only trigger on press
            log.debug(f"Button action: {action.name}")
            self.action_triggered.emit(action)

    def _update_held_from_dpad(self):
        """Update held action based on d-pad state."""
        # Check if any d-pad button is still held
        for btn, held in self._dpad_states.items():
            if held:
                if btn == sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP:
                    self._held_action = GamepadAction.UP
                elif btn == sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN:
                    self._held_action = GamepadAction.DOWN
                elif btn == sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT:
                    self._held_action = GamepadAction.LEFT
                elif btn == sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT:
                    self._held_action = GamepadAction.RIGHT
                return
        # No d-pad held, check analog stick
        self._update_held_from_axis()

    def _handle_axis(self, axis: int, value: int):
        """Handle analog stick movement."""
        # Store axis state first
        prev_state = self._axis_states.get(axis, 0)
        self._axis_states[axis] = value

        # Only handle left stick
        if axis not in (sdl2.SDL_CONTROLLER_AXIS_LEFTY, sdl2.SDL_CONTROLLER_AXIS_LEFTX):
            return

        # Determine action based on current value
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

        # Check if we crossed the threshold (new direction)
        was_active = abs(prev_state) >= AXIS_THRESHOLD
        is_active = abs(value) >= AXIS_THRESHOLD

        if action and is_active and not was_active:
            # Just crossed threshold - emit and start repeat
            log.debug(f"Axis action: {action.name}")
            self.action_triggered.emit(action)
            self._held_action = action
            self._held_since = sdl2.SDL_GetTicks()
            self._last_repeat = self._held_since
        elif was_active and not is_active:
            # Released - update held state
            self._update_held_from_axis()

    def _update_held_from_axis(self):
        """Update held action based on analog stick state."""
        # Check if stick is still held in any direction
        y_val = self._axis_states.get(sdl2.SDL_CONTROLLER_AXIS_LEFTY, 0)
        x_val = self._axis_states.get(sdl2.SDL_CONTROLLER_AXIS_LEFTX, 0)

        prev_held = self._held_action

        if y_val < -AXIS_THRESHOLD:
            self._held_action = GamepadAction.UP
        elif y_val > AXIS_THRESHOLD:
            self._held_action = GamepadAction.DOWN
        elif x_val < -AXIS_THRESHOLD:
            self._held_action = GamepadAction.LEFT
        elif x_val > AXIS_THRESHOLD:
            self._held_action = GamepadAction.RIGHT
        else:
            # Nothing held
            self._held_action = None
            # Emit release signal if we were holding something
            if prev_held is not None:
                self.direction_released.emit()


class GamepadManager(QObject):
    """Manages gamepad input for the launcher.

    Signals:
        action_triggered(GamepadAction): Navigation action from controller.
        controller_status_changed(bool, str): (connected, name) status change.
    """

    action_triggered = pyqtSignal(GamepadAction)
    direction_released = pyqtSignal()  # Emitted when no direction is held
    controller_status_changed = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._reader = None
        self._enabled = False

    def start(self):
        """Start listening for gamepad input."""
        if not SDL2_AVAILABLE:
            log.warning("Cannot start gamepad: SDL2 not available")
            return False

        if self._reader and self._reader.isRunning():
            return True

        self._reader = GamepadReader()
        self._reader.action_triggered.connect(self.action_triggered)
        self._reader.direction_released.connect(self.direction_released)
        self._reader.controller_connected.connect(
            lambda name: self.controller_status_changed.emit(True, name)
        )
        self._reader.controller_disconnected.connect(
            lambda: self.controller_status_changed.emit(False, "")
        )
        self._reader.start()
        self._enabled = True
        log.info("Gamepad manager started")
        return True

    def stop(self):
        """Stop listening for gamepad input."""
        if self._reader:
            self._reader.stop()
            self._reader = None
        self._enabled = False
        log.info("Gamepad manager stopped")

    @property
    def is_enabled(self) -> bool:
        """Whether gamepad input is currently being read."""
        return self._enabled and self._reader is not None and self._reader.isRunning()

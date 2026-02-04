"""Input handling package - gamepad and navigation."""

from .gamepad import GamepadAction, GamepadManager, SDL2_AVAILABLE
from .navigation import FocusPanel, NavigationManager

__all__ = [
    "GamepadAction",
    "GamepadManager",
    "SDL2_AVAILABLE",
    "FocusPanel",
    "NavigationManager",
]

"""play/monitor.py: Down + Select on one controller, whatever its D-pad is."""

from play.monitor import ABS_HAT0Y, BTN_DPAD_DOWN, BTN_SELECT, ComboState, is_controller

EV_KEY, EV_ABS = 0x01, 0x03
BTN_SOUTH = 0x130


def test_down_and_select_with_a_hat_dpad():
    # Xbox, 8BitDo, Switch Pro: the D-pad is ABS_HAT0Y, +1 down
    state = ComboState()
    assert not state.handle(EV_ABS, ABS_HAT0Y, 1)
    assert state.handle(EV_KEY, BTN_SELECT, 1)


def test_down_and_select_with_dpad_buttons_in_either_order():
    # The Steam Deck: the D-pad is four buttons
    state = ComboState()
    assert not state.handle(EV_KEY, BTN_SELECT, 1)
    assert state.handle(EV_KEY, BTN_DPAD_DOWN, 1)


def test_released_or_up_doesnt_count():
    state = ComboState()
    state.handle(EV_ABS, ABS_HAT0Y, 1)
    state.handle(EV_ABS, ABS_HAT0Y, 0)  # Let go
    assert not state.handle(EV_KEY, BTN_SELECT, 1)
    assert not state.handle(EV_ABS, ABS_HAT0Y, -1)  # Up
    assert not state.handle(EV_KEY, BTN_SOUTH, 1)


def test_fires_once_until_pressed_again():
    state = ComboState()
    state.handle(EV_ABS, ABS_HAT0Y, 1)
    assert state.handle(EV_KEY, BTN_SELECT, 1)
    assert not state.handle(EV_KEY, BTN_SELECT, 2)  # Held (key repeat)


def test_a_controller_needs_select_and_a_dpad():
    assert is_controller([BTN_SOUTH, BTN_SELECT], [ABS_HAT0Y])
    assert is_controller([BTN_SOUTH, BTN_SELECT, BTN_DPAD_DOWN], [])
    assert not is_controller([BTN_SOUTH], [ABS_HAT0Y])  # No Select
    assert not is_controller([BTN_SELECT], [])  # No D-pad

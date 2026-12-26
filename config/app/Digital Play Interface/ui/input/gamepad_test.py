"""Several controllers: each a player, every press shown, only P1 navigating."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from ui.input import gamepad
from ui.input.gamepad import GamepadAction, Players

sdl2 = pytest.importorskip("sdl2")


def test_each_controller_is_the_next_player_and_those_after_one_unplugged_move_up():
    players = Players()
    assert [players.add(c) for c in (10, 11, 12, 13)] == [1, 2, 3, 4]
    assert players.add(11) == 2  # Said again: the same
    players.remove(11)  # P2 unplugs: P3 and P4 become P2 and P3, the next one P4
    assert [players.player(c) for c in (10, 12, 13)] == [1, 2, 3] and players.add(14) == 4


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def reader(app):
    r = gamepad.GamepadReader()
    seen = {"actions": [], "presses": [], "players": []}
    r.action_triggered.connect(seen["actions"].append)
    r.button_pressed.connect(lambda player, button: seen["presses"].append((player, button)))
    r.players_changed.connect(seen["players"].append)
    pads = [gamepad._Pad(None, n, kind) for n, kind in ((1, "xbox"), (2, "playstation"), (3, "xbox"))]
    return r, pads, seen


def test_every_players_presses_show_but_only_p1_navigates(reader):
    r, (p1, p2, p3), seen = reader
    for pad in (p1, p2, p3):
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_A, True)
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_A, False)
    assert seen["presses"] == [(1, "A"), (2, "A"), (3, "A")]
    assert seen["actions"] == [GamepadAction.SELECT]  # Not P2's nor P3's
    for pad in (p2, p3):
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN, True)
        r._handle_axis(pad, sdl2.SDL_CONTROLLER_AXIS_LEFTY, 30000)
    assert seen["actions"] == [GamepadAction.SELECT] and p2.held is None and p3.held is None
    r._handle_button(p1, sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN, True)
    assert seen["actions"][-1] == GamepadAction.DOWN and p1.held == GamepadAction.DOWN


def test_triggers_and_sticks_show_once_each_time_they_are_pushed(reader):
    r, (p1, _, _), seen = reader
    for value in (5000, 20000, 32000, 1000, 25000):
        r._handle_axis(p1, sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT, value)
    r._handle_axis(p1, sdl2.SDL_CONTROLLER_AXIS_RIGHTX, -30000)
    assert seen["presses"] == [(1, "RT"), (1, "RT"), (1, "RS")]
    assert seen["actions"] == []  # Neither moves through the interface


def test_the_players_numbered_anew_in_the_order_given():
    players = Players()
    for c in (10, 11, 12):
        players.add(c)
    players.reorder([12, 10])  # 11 not named: after them
    assert [players.player(c) for c in (10, 11, 12)] == [2, 3, 1]


def test_a_player_but_p1_walks_its_label_with_the_d_pad_or_the_left_stick(reader):
    r, (p1, p2, p3), seen = reader
    walks = []
    r.walked.connect(lambda controller, x, y: walks.append((controller, x, y)))
    for instance, pad in zip((10, 11, 12), (p1, p2, p3)):
        pad.instance = instance
    r._handle_button(p1, sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT, True)  # P1: moves through the interface
    assert walks == [] and seen["actions"] == [GamepadAction.RIGHT]
    r._handle_button(p2, sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT, True)
    r._handle_button(p2, sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP, True)  # Both: diagonally, no faster
    r._handle_button(p2, sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT, False)
    r._handle_button(p2, sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP, False)
    assert walks == [(11, 1.0, 0.0), (11, 0.7, -0.7), (11, 0.0, -1.0), (11, 0.0, 0.0)]
    walks.clear()
    r._handle_axis(p3, sdl2.SDL_CONTROLLER_AXIS_LEFTX, 3000)  # Within the dead zone: nothing
    r._handle_axis(p3, sdl2.SDL_CONTROLLER_AXIS_LEFTX, -16384)  # Half way left: half speed
    r._handle_axis(p3, sdl2.SDL_CONTROLLER_AXIS_LEFTX, -16500)  # (The same tenth: not again)
    r._handle_axis(p3, sdl2.SDL_CONTROLLER_AXIS_LEFTX, 0)
    assert walks == [(12, -0.5, 0.0), (12, 0.0, 0.0)]
    assert seen["actions"] == [GamepadAction.RIGHT]  # None of theirs navigates

def test_a_controllers_charge_is_said_when_it_changes(reader):
    r, (p1, _, _), _ = reader
    said = []
    r.battery_changed.connect(lambda controller, level: said.append((controller, level)))
    r._pads[10] = p1
    event = sdl2.SDL_Event()
    event.type = sdl2.SDL_JOYBATTERYUPDATED
    event.jbattery.which = 10
    event.jbattery.level = sdl2.SDL_JOYSTICK_POWER_LOW
    r._handle_event(event)
    event.jbattery.which = 99  # Not one of its controllers
    r._handle_event(event)
    event.jbattery.which, event.jbattery.level = 10, sdl2.SDL_JOYSTICK_POWER_UNKNOWN
    r._handle_event(event)
    assert said == [(10, "low"), (10, "unknown")]


def test_a_controller_unplugged_moves_the_ones_after_it_up(reader, monkeypatch):
    r, (p1, p2, p3), seen = reader
    lights = []
    monkeypatch.setattr(sdl2, "SDL_GameControllerSetPlayerIndex", lambda handle, index: lights.append(index))
    monkeypatch.setattr(sdl2, "SDL_GameControllerClose", lambda handle: None)
    for instance, pad in zip((10, 11, 12), (p1, p2, p3)):
        r._pads[instance] = pad
        r._players.add(instance)
    r._close(11)  # P2 gone: P3 is P2, its lights say so, the ControllerBar too
    assert (p1.player, p3.player) == (1, 2) and lights == [1]
    assert seen["players"][-1] == [(1, "xbox", 10, ""), (2, "xbox", 12, "")]


def test_the_combo_makes_a_controller_p1_and_p1_takes_its_place(reader, monkeypatch):
    r, (p1, p2, p3), seen = reader
    monkeypatch.setattr(sdl2, "SDL_GameControllerSetPlayerIndex", lambda handle, index: None)
    for instance, pad in zip((10, 11, 12), (p1, p2, p3)):
        r._pads[instance] = pad
        r._players.add(instance)

    def press(pad, buttons):
        for button in buttons:
            r._handle_button(pad, button, True)
            r._handle_button(pad, button, False)

    combo = gamepad.TO_P1_COMBO
    press(p3, combo[:5] + (sdl2.SDL_CONTROLLER_BUTTON_START,) + combo[5:])  # Broken off: nothing
    assert (p1.player, p2.player, p3.player) == (1, 2, 3)
    press(p3, combo[:3] + combo)  # Started over in the middle: counts from there
    assert (p1.player, p2.player, p3.player) == (3, 2, 1)
    assert seen["players"][-1] == [(1, "xbox", 12, ""), (2, "playstation", 11, ""), (3, "xbox", 10, "")]
    press(p3, combo)  # Already P1: stays
    assert p3.player == 1


def test_a_player_but_p1_turns_its_label_with_the_right_stick(reader):
    r, (p1, p2, _), seen = reader
    aims = []
    r.aimed.connect(lambda controller, x, y: aims.append((controller, x, y)))
    p1.instance, p2.instance = 10, 11
    r._handle_axis(p1, sdl2.SDL_CONTROLLER_AXIS_RIGHTX, 32767)  # P1: nothing
    r._handle_axis(p2, sdl2.SDL_CONTROLLER_AXIS_RIGHTX, 2000)  # Within the dead zone: nothing
    r._handle_axis(p2, sdl2.SDL_CONTROLLER_AXIS_RIGHTX, -32767)
    r._handle_axis(p2, sdl2.SDL_CONTROLLER_AXIS_RIGHTY, 32767)  # Down and left: no further than all the way
    r._handle_axis(p2, sdl2.SDL_CONTROLLER_AXIS_RIGHTX, 0)
    r._handle_axis(p2, sdl2.SDL_CONTROLLER_AXIS_RIGHTY, 0)
    assert aims == [(11, -1.0, 0.0), (11, -0.7, 0.7), (11, 0.0, 1.0), (11, 0.0, 0.0)]


def test_both_triggers_kick_and_both_shoulders_dash_but_not_p1s(reader):
    r, (p1, p2, _), seen = reader
    kicks, dashes = [], []
    r.kicked.connect(kicks.append)
    r.dashed.connect(dashes.append)
    p1.instance, p2.instance = 10, 11
    for pad in (p1, p2):
        r._handle_axis(pad, sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT, 30000)
        r._handle_axis(pad, sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT, 30000)  # The second pulled: a kick
        r._handle_axis(pad, sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT, 32000)  # (Still pulled: not again)
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER, True)
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER, True)  # Both: a dash
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER, False)
        r._handle_button(pad, sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER, True)  # Again, the other still held
    assert kicks == [11] and dashes == [11, 11]


def test_the_decks_own_controls_are_a_controller_only_while_no_other_is(reader, monkeypatch):
    r, _, seen = reader
    devices = {0: (gamepad.BUILT_IN, 20), 1: ((0x2DC8, 0x301C), 21), 2: ((0x057E, 0x2006), 22)}  # index: id, instance
    connected = [0]
    monkeypatch.setattr(sdl2, "SDL_NumJoysticks", lambda: len(connected))
    monkeypatch.setattr(sdl2, "SDL_IsGameController", lambda i: True)
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceInstanceID", lambda i: devices[connected[i]][1])
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceVendor", lambda i: devices[connected[i]][0][0])
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceProduct", lambda i: devices[connected[i]][0][1])
    monkeypatch.setattr(sdl2, "SDL_GameControllerOpen", lambda i: object())
    monkeypatch.setattr(sdl2, "SDL_GameControllerClose", lambda handle: None)
    for name in ("SDL_GameControllerSetPlayerIndex", "SDL_GameControllerPath", "SDL_GameControllerName",
                 "SDL_JoystickCurrentPowerLevel", "SDL_GameControllerGetJoystick"):
        monkeypatch.setattr(sdl2, name, lambda *args: None)
    monkeypatch.setattr(gamepad, "_kind", lambda handle: "xbox")

    def players():
        return [instance for _, _, instance, _ in seen["players"][-1]]

    r._open(0)  # Alone: the Deck is P1
    assert players() == [20]
    connected.append(1)
    r._open(1)  # Another connects: the Deck is no controller, the other is P1
    assert players() == [21] and r._pads[21].player == 1
    r._open(0)  # SDL saying the Deck is there again: still not one
    connected.append(2)
    r._open(2)
    assert players() == [21, 22]
    connected.remove(1)
    r._close(21)  # One other left: still not the Deck
    assert players() == [22]
    connected.remove(2)
    r._close(22)  # None left: the Deck is P1 again
    assert players() == [20] and r._pads[20].player == 1


def test_the_services_pair_of_joy_cons_is_no_controller_sdls_own_pair_is(reader, monkeypatch):
    r, _, seen = reader
    devices = [((0x057E, 0x2008), "/dev/input/event30", 40), ((0x057E, 0x2008), "nintendo_joycons_combined", 41)]
    monkeypatch.setattr(sdl2, "SDL_IsGameController", lambda i: True)
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceInstanceID", lambda i: devices[i][2])
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceVendor", lambda i: devices[i][0][0])
    monkeypatch.setattr(sdl2, "SDL_JoystickGetDeviceProduct", lambda i: devices[i][0][1])
    monkeypatch.setattr(sdl2, "SDL_JoystickPathForIndex", lambda i: devices[i][1].encode())
    monkeypatch.setattr(sdl2, "SDL_GameControllerOpen", lambda i: object())
    for name in ("SDL_GameControllerSetPlayerIndex", "SDL_GameControllerPath", "SDL_GameControllerName",
                 "SDL_JoystickCurrentPowerLevel", "SDL_GameControllerGetJoystick"):
        monkeypatch.setattr(sdl2, name, lambda *args: None)
    monkeypatch.setattr(gamepad, "_kind", lambda handle: "nintendo")
    r._open(0)  # The service's, made for the games
    assert 40 not in r._pads
    r._open(1)  # SDL's
    assert list(r._pads) == [41]

"""The players' order passed on to the games: each controller's event device, P1's first."""

from pathlib import Path

from play import controller_order
from play.controller_order import CONTROLLERS_ENV, environment, gamepad_device


def _event(sys_root: Path, event: str, keys: str):
    folder = sys_root / "class/input" / event / "device/capabilities"
    folder.mkdir(parents=True)
    (folder / "key").write_text(keys + "\n")


GAMEPAD_KEYS = "7fdb000000000000 0 0 0 0"  # BTN_SOUTH .. BTN_THUMBR: the fifth word from the end
MOTION_KEYS = "0"  # A controller's motion sensors: no buttons


def _hidraw(sys_root: Path, hidraw: str, events: list[str]):
    for i, event in enumerate(events):
        (sys_root / "class/hidraw" / hidraw / "device/input" / f"input{40 + i}" / event).mkdir(parents=True)


def test_an_event_device_is_itself_and_a_hid_ones_is_its_gamepad_under_it(tmp_path):
    _event(tmp_path, "event17", GAMEPAD_KEYS)
    _event(tmp_path, "event18", MOTION_KEYS)
    _hidraw(tmp_path, "hidraw6", ["event18", "event17"])  # The sensors listed first
    assert gamepad_device("/dev/input/event5", tmp_path) == "/dev/input/event5"
    assert gamepad_device("/dev/hidraw6", tmp_path) == "/dev/input/event17"
    assert gamepad_device("/dev/hidraw9", tmp_path) is None  # Gone
    assert gamepad_device("", tmp_path) is None


def test_the_launch_gets_them_in_the_players_order(tmp_path):
    _event(tmp_path, "event17", GAMEPAD_KEYS)
    _hidraw(tmp_path, "hidraw6", ["event17"])
    paths = ["/dev/hidraw6", "/dev/input/event4", "/dev/hidraw9"]
    assert environment(paths, tmp_path) == {CONTROLLERS_ENV: "/dev/input/event17:/dev/input/event4"}
    assert environment([], tmp_path) == {}


def test_a_key_is_read_from_the_right_word():
    assert controller_order._has_key(GAMEPAD_KEYS, 0x130)  # BTN_SOUTH
    assert not controller_order._has_key(GAMEPAD_KEYS, 0x120)
    assert controller_order._has_key("1 0", 64) and not controller_order._has_key("1 0", 0)
    assert not controller_order._has_key("1", 64)


def test_a_launch_passes_the_order_on(monkeypatch, tmp_path):
    from play import launch
    seen = {}

    class Process:
        pid = 1

    def popen(argv, **kwargs):
        seen["env"] = kwargs.get("env")
        return Process()
    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    monkeypatch.setattr(launch, "_record_running", lambda pid: None)
    launch.start("true", controllers=["/dev/input/event4", "/dev/input/event2"])
    assert seen["env"][CONTROLLERS_ENV] == "/dev/input/event4:/dev/input/event2"
    launch.start("true")
    assert seen["env"] is None  # (Its own environment, as before)


def test_a_pair_of_joy_cons_is_given_as_its_pairs_controller_the_first_sdl_made_the_first_pair(tmp_path):
    pairs = tmp_path / "joycon-pairs"
    pairs.write_text("/dev/input/event30 /dev/input/event22 /dev/input/event24\n"
                     "/dev/input/event31 /dev/input/event25 /dev/input/event26\n")
    combined = controller_order.COMBINED
    players = [(1, "nintendo", 9, combined), (2, "xbox", 3, "/dev/input/event4"), (3, "nintendo", 7, combined)]
    paths = controller_order.player_devices(players)  # P1's pair SDL made second (its number is the higher)
    assert paths == [f"{combined}/1", "/dev/input/event4", f"{combined}/0"]
    assert environment(paths, tmp_path, pairs) == {
        CONTROLLERS_ENV: "/dev/input/event31:/dev/input/event4:/dev/input/event30"}
    assert gamepad_device(f"{combined}/2", tmp_path, pairs) is None  # Not paired (yet) by the service
    assert gamepad_device(f"{combined}/0", tmp_path, tmp_path / "none") is None  # No service

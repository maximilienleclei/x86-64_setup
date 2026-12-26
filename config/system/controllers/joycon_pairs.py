#!/usr/bin/python
"""A left and a right Joy-Con are one controller in games too, as in the Digital Play Interface: paired in the order
they connect, with nothing to press.

The interface reads them through SDL, which pairs the first left Joy-Con not paired yet with the first such right
one, in the order they connected; one of them gone, the other is free again and pairs with the next one free (SDL's
HIDAPI_CreateCombinedJoyCons). This service pairs them by the same rule, for the games: for each pair it makes one
controller, "Nintendo Switch Combined Joy-Cons", as joycond makes it (its name, ids, buttons and sticks: SDL and the
community's database know it), and sends it both halves' presses. It takes the two halves for itself (EVIOCGRAB),
lists the pairs in PAIRS (in the order they were made: the interface's pairs are passed on to the games in that
order, the Digital Play Interface's play/controller_order.py), and the games' sandbox hides the halves
(config/app/lib/sandbox.sh, sandbox_input_binds). A Joy-Con without a partner is left alone: a game sees it as it
is, a controller held sideways.

Joy-Cons come and go as the kernel says (its uevents, NETLINK_KOBJECT_UEVENT): nothing is checked on a timer.
Their rumble and player lights aren't passed on. Read its log with journalctl -u x86-64-setup-joycon-pairs.
"""

import fcntl
import os
from pathlib import Path
import select
import socket
import struct

SYS_INPUT = Path("/sys/class/input")
PAIRS = Path("/run/x86-64-setup/joycon-pairs")  # One line per pair: its controller, its left, its right half
UINPUT = "/dev/uinput"
NETLINK_KOBJECT_UEVENT = 15  # (linux/netlink.h; Python names no such constant)
NINTENDO = "057e"
LEFT, RIGHT = "2006", "2007"  # The Joy-Cons' products (hid-nintendo names them "Joy-Con (L)" and "Joy-Con (R)")
NAME = "Nintendo Switch Combined Joy-Cons"
VENDOR, PRODUCT, BUS_VIRTUAL = 0x057E, 0x2008, 0x06  # joycond's

EVENT = struct.Struct("llHHi")  # struct input_event: time (2 longs), type, code, value
EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST = 0x130, 0x131, 0x133, 0x134
BTN_Z, BTN_TL, BTN_TR, BTN_TL2, BTN_TR2 = 0x135, 0x136, 0x137, 0x138, 0x139
BTN_SELECT, BTN_START, BTN_MODE, BTN_THUMBL, BTN_THUMBR = 0x13A, 0x13B, 0x13C, 0x13D, 0x13E
BTN_DPAD = (0x220, 0x221, 0x222, 0x223)
BTN_TRIGGER_HAPPY = (0x2C0, 0x2C1, 0x2C2, 0x2C3)
ABS_X, ABS_Y, ABS_RX, ABS_RY = 0x00, 0x01, 0x03, 0x04
KEYS = (BTN_SELECT, BTN_Z, BTN_THUMBL, BTN_START, BTN_MODE, BTN_THUMBR, BTN_SOUTH, BTN_EAST, BTN_NORTH, BTN_WEST,
        *BTN_DPAD, BTN_TL, BTN_TR, BTN_TL2, BTN_TR2, *BTN_TRIGGER_HAPPY)
STICKS = (ABS_X, ABS_Y, ABS_RX, ABS_RY)  # The left Joy-Con's stick is X, Y; the right one's RX, RY
STICK_RANGE = (-32767, 32767, 250, 500)  # Minimum, maximum, fuzz, flat: hid-nintendo's
# A half's buttons on the rail (SL and SR), which held together are no shoulders: joycond's extra buttons
RAIL = {LEFT: {BTN_TR: BTN_TRIGGER_HAPPY[0], BTN_TR2: BTN_TRIGGER_HAPPY[1]},
        RIGHT: {BTN_TL: BTN_TRIGGER_HAPPY[2], BTN_TL2: BTN_TRIGGER_HAPPY[3]}}

# ioctl numbers (linux/input.h, linux/uinput.h)
EVIOCGRAB = 0x40044590
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT = 0x40045564, 0x40045565, 0x40045567
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_DEV_SETUP, UI_ABS_SETUP = 0x405C5503, 0x401C5504
SETUP = struct.Struct("HHHH80sI")  # struct uinput_setup: input_id, name, ff_effects_max
ABS_SETUP = struct.Struct("H2xiiiiii")  # struct uinput_abs_setup: code, input_absinfo


def ui_get_sysname(length: int) -> int:
    return 0x80000000 | length << 16 | ord("U") << 8 | 44


def side(event: str, sys_input: Path = SYS_INPUT) -> str | None:
    """LEFT or RIGHT for a Joy-Con's buttons ("event22"), None for anything else (its motion sensors included)."""
    device = sys_input / event / "device"
    try:
        vendor = (device / "id/vendor").read_text().strip()
        product = (device / "id/product").read_text().strip()
        name = (device / "name").read_text().strip()
    except OSError:
        return None
    if vendor != NINTENDO or product not in (LEFT, RIGHT) or "IMU" in name:
        return None
    return product


class Pairs:
    """Which Joy-Cons are paired: the first free left with the first free right, in the order they connected."""

    def __init__(self):
        self.order: list[str] = []  # The Joy-Cons connected (their event devices), in the order they did
        self.side: dict[str, str] = {}
        self.pairs: list[tuple[str, str]] = []  # (left, right), in the order they were made

    def connect(self, event: str, its_side: str) -> list[tuple[str, str]]:
        """A Joy-Con connected: the pairs made."""
        if event in self.side:
            return []
        self.order.append(event)
        self.side[event] = its_side
        return self._pair()

    def disconnect(self, event: str) -> tuple[tuple[str, str] | None, list[tuple[str, str]]]:
        """A Joy-Con gone: the pair it was in (its partner free again), and the pairs made since."""
        if event not in self.side:
            return None, []
        self.order.remove(event)
        del self.side[event]
        broken = next((p for p in self.pairs if event in p), None)
        if broken:
            self.pairs.remove(broken)
        return broken, self._pair()

    def _pair(self) -> list[tuple[str, str]]:
        made = []
        while True:
            paired = {e for p in self.pairs for e in p}
            free = [e for e in self.order if e not in paired]
            left = next((e for e in free if self.side[e] == LEFT), None)
            right = next((e for e in free if self.side[e] == RIGHT), None)
            if not (left and right):
                return made
            self.pairs.append((left, right))
            made.append((left, right))


def translate(its_side: str, event_type: int, code: int) -> int | None:
    """The combined controller's code for a half's event; None: not passed on."""
    if event_type == EV_KEY:
        return RAIL[its_side].get(code, code)
    if event_type == EV_ABS:
        return code if code in STICKS else None
    if event_type == EV_SYN:
        return code
    return None


class Combined:
    """One pair's controller, made with uinput, and its halves taken."""

    def __init__(self, left: str, right: str):
        self.halves = {}
        self.fd = os.open(UINPUT, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for key in KEYS:
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, key)
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_ABS)
            for axis in STICKS:
                fcntl.ioctl(self.fd, UI_SET_ABSBIT, axis)
                low, high, fuzz, flat = STICK_RANGE
                fcntl.ioctl(self.fd, UI_ABS_SETUP, ABS_SETUP.pack(axis, 0, low, high, fuzz, flat, 0))
            fcntl.ioctl(self.fd, UI_DEV_SETUP, SETUP.pack(BUS_VIRTUAL, VENDOR, PRODUCT, 0, NAME.encode(), 0))
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
            sysname = fcntl.ioctl(self.fd, ui_get_sysname(64), bytes(64)).split(b"\0")[0].decode()  # "input83"
            self.event = next(p.name for p in (Path("/sys/devices/virtual/input") / sysname).glob("event*"))
            for event, its_side in ((left, LEFT), (right, RIGHT)):
                half = os.open(f"/dev/input/{event}", os.O_RDONLY | os.O_NONBLOCK)
                self.halves[half] = its_side
                fcntl.ioctl(half, EVIOCGRAB, 1)
        except (OSError, StopIteration):
            self.close()
            raise

    def relay(self, half: int) -> bool:
        """A half's events passed on; False: it's gone."""
        try:
            data = os.read(half, EVENT.size * 64)
        except BlockingIOError:
            return True
        except OSError:
            return False
        if not data:
            return False
        out = bytearray()
        for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
            sec, usec, event_type, code, value = EVENT.unpack_from(data, offset)
            mapped = translate(self.halves[half], event_type, code)
            if mapped is not None:
                out += EVENT.pack(sec, usec, event_type, mapped, value)
        if out:
            try:
                os.write(self.fd, out)
            except OSError:
                pass
        return True

    def close(self):
        for half in self.halves:
            os.close(half)  # Its grab goes with it
        self.halves = {}
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        except OSError:
            pass
        os.close(self.fd)


def write_pairs(combined: dict[tuple[str, str], Combined], order: list[tuple[str, str]]):
    PAIRS.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"/dev/input/{combined[p].event} /dev/input/{p[0]} /dev/input/{p[1]}\n" for p in order if p in combined]
    temporary = PAIRS.with_suffix(".new")
    temporary.write_text("".join(lines))
    temporary.chmod(0o644)
    temporary.replace(PAIRS)


def uevents() -> socket.socket:
    """The kernel's word on each device added or removed."""
    sock = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, NETLINK_KOBJECT_UEVENT)
    sock.bind((0, 1))  # The kernel's group (1); 0: the kernel picks this socket's address
    return sock


def parse_uevent(message: bytes) -> tuple[str, str] | None:
    """(action, event device) of an input event device's uevent ("add", "event22"); None for any other."""
    fields = dict(f.split("=", 1) for f in message.decode(errors="replace").split("\0") if "=" in f)
    name = fields.get("DEVNAME", "")
    if fields.get("SUBSYSTEM") != "input" or not name.startswith("input/event"):
        return None
    return fields.get("ACTION", ""), name.removeprefix("input/")


def main():
    sock = uevents()  # Before the scan: none connecting meanwhile is missed
    pairs = Pairs()
    combined: dict[tuple[str, str], Combined] = {}

    def make(made: list[tuple[str, str]]):
        for left, right in made:
            try:
                combined[(left, right)] = Combined(left, right)
                print(f"Paired {left} (L) and {right} (R): {combined[(left, right)].event}", flush=True)
            except OSError as error:
                print(f"Couldn't pair {left} and {right}: {error}", flush=True)

    def gone(event: str):
        broken, made = pairs.disconnect(event)
        if broken and broken in combined:
            combined.pop(broken).close()
            print(f"{event} gone: {broken[0]} and {broken[1]} no longer paired", flush=True)
        make(made)

    events = sorted((p.name for p in SYS_INPUT.glob("event*")), key=lambda e: int(e.removeprefix("event")))
    for event in events:
        its_side = side(event)
        if its_side:
            make(pairs.connect(event, its_side))
    write_pairs(combined, pairs.pairs)
    while True:
        halves = {half: c for c in combined.values() for half in c.halves}
        ready, _, _ = select.select([sock, *halves], [], [])
        changed = False
        for fd in ready:
            if fd is sock:
                uevent = parse_uevent(sock.recv(65536))
                if not uevent:
                    continue
                action, event = uevent
                if action == "add" and (its_side := side(event)):
                    make(pairs.connect(event, its_side))
                    changed = True
                elif action == "remove" and event in pairs.side:
                    gone(event)
                    changed = True
            elif fd not in halves[fd].halves:
                continue  # Its pair was undone a moment ago, in this same round
            elif not halves[fd].relay(fd):
                its_pair = next(p for p, c in combined.items() if c is halves[fd])
                gone(its_pair[0] if halves[fd].halves[fd] == LEFT else its_pair[1])
                changed = True
        if changed:
            write_pairs(combined, pairs.pairs)


if __name__ == "__main__":
    main()

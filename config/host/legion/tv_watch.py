#!/usr/bin/python
"""Log the Sony TV's connection to this machine, so that a blackout can be explained afterwards.

The TV (a BRAVIA on Google TV: AArch64_setup's tv.md) restarted several times on 2026-12-09, each a kernel panic of
its own ("oomdlockup: hung tasks": its video and audio drivers stuck), seen from here only as the HDMI link dropping.
This writes both sides to the journal (journalctl --user -t x86-64-setup-tv-watch):

- the TV, over adb, every minute: since when it is up, its load and free memory (logged every 10 minutes, or at once
  when high), a restart with the reasons it gives for it, and when it stops or starts answering;
- this machine's HDMI and DisplayPort connectors on every change: connected or not, the EDID product of what is
  there (the TV's changes with its input format), and KScreen's mode, HDR and VRR for it.

The TV profile script (sony-tv-profile) logs what it applies to the TV in the same journal.
"""

import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

TV = os.environ.get("TV_ADB", "192.168.2.14:5555")  # The TV's address on the home network (tv.md, "Get adb access")
DRM = Path("/sys/class/drm")
POLL_SECONDS = 60
QUIET_EVERY = 600  # A normal reading is logged this often
HIGH_LOAD = 16.0  # One-minute load average above which a reading is logged at once (the TV has 4 cores)
LOW_MEMORY_KB = 300_000
SETTLE_SECONDS = 3  # A connector change is looked at once the burst of events it makes is over
# The TV's report of its own state: uptime and load, free memory, why it last started, and its last starts
TV_COMMAND = (
    "cat /proc/uptime /proc/loadavg; grep MemAvailable /proc/meminfo; "
    "getprop sys.boot.reason; getprop persist.sys.boot.reason.history"
)


def log(message: str) -> None:
    print(message, flush=True)


def edid_summary(edid: bytes) -> str:
    """Manufacturer, product code and monitor name of an EDID, or '' for none."""
    if len(edid) < 128:
        return ""
    word = int.from_bytes(edid[8:10], "big")
    maker = "".join(chr(64 + ((word >> shift) & 0x1F)) for shift in (10, 5, 0))
    product = int.from_bytes(edid[10:12], "little")
    name = ""
    for offset in range(54, 126, 18):
        block = edid[offset:offset + 18]
        if block[:3] == b"\0\0\0" and block[3] == 0xFC:
            name = block[5:].split(b"\n", 1)[0].decode("ascii", "replace").strip()
    return f"{maker} {product:04x} {name}".strip()


def connectors(drm: Path = DRM) -> dict[str, str]:
    """Each HDMI or DisplayPort connector: connected or not, and what its EDID says is there."""
    found = {}
    for path in sorted(drm.glob("card*-*")):
        if "HDMI" not in path.name and "DP" not in path.name:
            continue
        try:
            status = (path / "status").read_text().strip()
            edid = (path / "edid").read_bytes() if status == "connected" else b""
        except OSError:
            continue
        found[path.name.split("-", 1)[1]] = f"{status} {edid_summary(edid)}".strip()
    return found


def kscreen() -> str:
    """KScreen's view of each enabled output: its mode, HDR and VRR."""
    try:
        result = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=10, check=True)
        outputs = json.loads(result.stdout)["outputs"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        return f"KScreen unavailable ({error})"
    parts = []
    for output in outputs:
        if not output.get("enabled"):
            continue
        mode = next((m for m in output.get("modes", []) if m.get("id") == output.get("currentModeId")), {})
        size = mode.get("size", {})
        parts.append(
            f"{output.get('name')} {size.get('width')}x{size.get('height')}@{round(mode.get('refreshRate', 0), 2)}"
            f" hdr={output.get('hdr')} vrr={output.get('vrrPolicy')}"
        )
    return "; ".join(parts) or "no output enabled"


def read_tv(address: str = TV) -> dict | None:
    """The TV's report of its state, or None when it does not answer (off, asleep, or off the network)."""
    def adb(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["adb", *args], capture_output=True, text=True, timeout=20)

    try:
        if address not in adb("devices").stdout:
            adb("connect", address)
        result = adb("-s", address, "shell", TV_COMMAND)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) < 4:
        return None
    return parse_tv(lines)


def parse_tv(lines: list[str]) -> dict:
    uptime = float(lines[0].split()[0])
    load = float(lines[1].split()[0])
    memory = int(lines[2].split()[1]) if lines[2].startswith("MemAvailable") else -1
    return {
        "booted": time.time() - uptime,
        "load": load,
        "memory_kb": memory,
        "reason": lines[3].strip() if len(lines) > 3 else "",
        "history": " | ".join(line.strip() for line in lines[4:] if line.strip()),
    }


def restarted(previous_boot: float | None, boot: float) -> bool:
    """Whether the TV started again since the last reading (its uptime counted from a later time)."""
    return previous_boot is not None and boot - previous_boot > 120


def when(seconds: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(seconds))


class Watch:
    def __init__(self) -> None:
        self.boot: float | None = None
        self.answering: bool | None = None
        self.logged_at = 0.0
        self.connectors = connectors()

    def poll_tv(self, why: str = "") -> None:
        state = read_tv()
        if state is None:
            if self.answering is not False:
                log(f"TV: not answering{why}")
            self.answering = False
            return
        if self.answering is False:
            log(f"TV: answering again{why}")
        self.answering = True
        if self.boot is None:
            log(f"TV: up since {when(state['booted'])}, last start: {state['reason']} (before: {state['history']})")
        elif restarted(self.boot, state["booted"]):
            log(f"TV: RESTARTED at {when(state['booted'])}: {state['reason']} (history: {state['history']})")
        self.boot = state["booted"]
        busy = state["load"] > HIGH_LOAD or 0 <= state["memory_kb"] < LOW_MEMORY_KB
        if busy or why or time.time() - self.logged_at >= QUIET_EVERY:
            mark = " HIGH" if busy else ""
            log(f"TV:{mark} load {state['load']}, {state['memory_kb'] // 1024} MB free{why}")
            self.logged_at = time.time()

    def connectors_changed(self) -> None:
        now = connectors()
        changes = [
            f"{name}: {self.connectors.get(name, 'absent')} -> {now.get(name, 'absent')}"
            for name in sorted(set(now) | set(self.connectors))
            if now.get(name) != self.connectors.get(name)
        ]
        self.connectors = now
        if changes:
            log(f"HDMI: {'; '.join(changes)}")
            log(f"Screens: {kscreen()}")
            self.poll_tv(" (after a connector change)")


def main() -> None:
    watch = Watch()
    log(f"Watching: {'; '.join(f'{k}: {v}' for k, v in watch.connectors.items())}")
    log(f"Screens: {kscreen()}")
    watch.poll_tv()
    monitor = subprocess.Popen(
        ["udevadm", "monitor", "--udev", "--subsystem-match=drm"], stdout=subprocess.PIPE, text=True,
    )
    selector = selectors.DefaultSelector()
    selector.register(monitor.stdout, selectors.EVENT_READ)
    next_poll = time.monotonic() + POLL_SECONDS
    settle_at = None
    while True:
        timeout = min(next_poll, settle_at or next_poll) - time.monotonic()
        for _key, _events in selector.select(max(timeout, 0)):
            line = monitor.stdout.readline()
            if not line:
                sys.exit("udevadm monitor ended")
            if " change " in line or " add " in line or " remove " in line:
                settle_at = time.monotonic() + SETTLE_SECONDS
        if settle_at is not None and time.monotonic() >= settle_at:
            settle_at = None
            watch.connectors_changed()
        if time.monotonic() >= next_poll:
            next_poll = time.monotonic() + POLL_SECONDS
            watch.poll_tv()


if __name__ == "__main__":
    main()

#!/usr/bin/python
"""Log the Sony TV's connection to this machine, so that a blackout can be explained afterwards.

The TV (a BRAVIA on Google TV: AArch64_setup's tv.md) restarted several times on 2026-12-09, each a kernel panic of
its own ("oomdlockup: hung tasks": its video and audio drivers stuck), seen from here only as the HDMI link dropping.
This writes both sides to the journal (journalctl --user -t x86-64-setup-tv-watch):

- the TV, over adb, every minute: since when it is up, how much of a core its video thread (MLVdo_thread, the one that
  hung) used since the last reading, and its free memory (logged every 10 minutes, or at once when unusual), a restart with the reasons it gives for it, and when it stops or starts answering;
- this machine's HDMI and DisplayPort connectors on every change: connected or not, the EDID product of what is
  there (the TV's changes with its input format), and KScreen's mode, HDR and VRR for it.

The TV profile script (sony-tv-profile) logs what it applies to the TV in the same journal.

It also brings the picture back. Legion's HDMI port does not notice the cable come out or back in (it still reads
"connected", and no hotplug event comes: 2026-12-13), so legion kept its laptop panel off with the TV gone, and after a
replug sent nothing the TV could show. Every 15 seconds this asks the TV whether, awake and on legion's input, it gets
a signal; after 20 seconds without one while legion's screen is on, display-tv turns the laptop panel on and restarts
the HDMI link (again every minute until the TV has a picture), then goes back to the TV alone. It logs the TV's
"picture off" (its screen dark, its sound on) turning on and off too.
"""

import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import time

# The TV's address on the home network (tv.md, "Get adb access"): where to look first. The router may give it another
# after a restart (192.168.2.26 on 2026-12-13), so when it does not answer there it is looked for (find_tv)
TV = os.environ.get("TV_ADB", "192.168.2.14:5555")
TV_MODEL = "BRAVIA"  # In the TV's ro.product.model ("BRAVIA 4K VH22")
DRM = Path("/sys/class/drm")
POLL_SECONDS = 60
QUIET_EVERY = 600  # A normal reading is logged this often
# The video thread's share of a core above which a reading is logged at once: 0.42 with HDR on all day, about 0.1
# without. The load average says nothing here: dozens of the TV's driver threads wait in it all the time, idle
BUSY_VIDEO = 0.5
CLOCK_TICKS = 100  # The TV's kernel counts CPU time in hundredths of a second
LOW_MEMORY_KB = 300_000
SETTLE_SECONDS = 3  # A connector change is looked at once the burst of events it makes is over
SIGNAL_POLL_SECONDS = 15
NO_SIGNAL_SECONDS = 20  # Longer than the TV takes to show a new mode (a few seconds without a signal)
RECOVER_EVERY = 60
LEGION_INPUT = "HW4"  # The TV's HDMI 4, legion's (the end of the TV's input ID for it)
DISPLAY_TV = "/home/max/.local/bin/display-tv"
# What the TV shows: awake or not, the app in front (com.sony.dtv.tvx shows its inputs), the input it plays, and its
# player's last signal reports and picture-off changes from its log
SIGNAL_COMMAND = (
    "dumpsys power | grep -m1 mWakefulness=; "
    "dumpsys activity activities | grep -m1 mResumedActivity; "
    "dumpsys tv_input 2>/dev/null | grep -m1 'inputId:'; "
    "logcat -d -s Tvx-TvPlayer:D SonySystemService:I 2>/dev/null "
    "| grep -E 'onSignalStatusChanged|NoSignalWallPaper|PictureOffController' | tail -n 40"
)
# The TV's report of its own state: uptime and load, free memory, the video thread's CPU time (its process ID and
# user and system clock ticks), why it last started, and its last starts
TV_COMMAND = (
    "cat /proc/uptime /proc/loadavg; grep MemAvailable /proc/meminfo; "
    "p=$(grep -l '^MLVdo_thread$' /proc/[0-9]*/comm 2>/dev/null | head -1 | cut -d/ -f3); "
    "if [ -n \"$p\" ]; then echo \"video $p $(cut -d' ' -f14,15 /proc/$p/stat)\"; else echo video none; fi; "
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
    if result.returncode != 0 or len(lines) < 5:
        return None
    return parse_tv(lines)


def parse_tv(lines: list[str]) -> dict:
    uptime = float(lines[0].split()[0])
    load = float(lines[1].split()[0])
    memory = int(lines[2].split()[1]) if lines[2].startswith("MemAvailable") else -1
    video = lines[3].split()  # "video <pid> <user ticks> <system ticks>", or "video none"
    return {
        "booted": time.time() - uptime,
        "load": load,
        "memory_kb": memory,
        "video": (int(video[1]), int(video[2]) + int(video[3])) if len(video) == 4 else None,
        "read_at": time.monotonic(),
        "reason": lines[4].strip(),
        "history": " | ".join(line.strip() for line in lines[5:] if line.strip()),
    }


def adb_addresses(services: str) -> list[str]:
    """The adb-over-network addresses in `adb mdns services`' list (adb-tls-connect's are for pairing, not 5555)."""
    found = []
    for line in services.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1].startswith("_adb._tcp"):
            found.append(fields[2])
    return found


def find_tv() -> str | None:
    """The TV's adb address among the devices that announce one on the network, or None."""
    def adb(*args: str) -> str:
        return subprocess.run(["adb", *args], capture_output=True, text=True, timeout=20).stdout

    try:
        for address in adb_addresses(adb("mdns", "services")):
            adb("connect", address)
            if TV_MODEL in adb("-s", address, "shell", "getprop ro.product.model"):
                return address
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def read_signal(address: str = TV) -> dict | None:
    """What the TV shows (parse_signal), or None when it does not answer."""
    try:
        result = subprocess.run(
            ["adb", "-s", address, "shell", SIGNAL_COMMAND], capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return parse_signal(result.stdout.splitlines())


def parse_signal(lines: list[str]) -> dict:
    """Whether the TV is awake and showing legion's input, whether its player last reported a video signal there
    (None: no report left in its log), and its last picture-off change ("start" or "stop", with its time).

    The player does not always report a signal coming back (20:32 on 2026-12-13: only its "no signal" wallpaper
    ending), so that wallpaper starting and ending counts as a report too."""
    awake = any("mWakefulness=Awake" in line for line in lines)
    resumed = next((line for line in lines if "mResumedActivity" in line), "")
    input_id = next((line.split(":", 1)[1].strip() for line in lines if line.strip().startswith("inputId:")), "")
    video = None
    picture_off = None
    for line in lines:
        if "onSignalStatusChanged" in line and "video: " in line:
            video = line.split("video: ", 1)[1].split()[0] == "true"
        elif "[NoSignalWallPaper] Start" in line:
            video = False
        elif "[NoSignalWallPaper] End" in line:
            video = True
        elif "PictureOffController " in line:
            words = line.split("PictureOffController ", 1)[1].split()
            if words:
                picture_off = (words[0].rstrip(":"), " ".join(line.split()[:2]))
    return {
        "on_legion": awake and "com.sony.dtv.tvx/" in resumed and input_id.endswith("/" + LEGION_INPUT),
        "video": video,
        "picture_off": picture_off,
    }


def legion_screen_on() -> bool:
    """Whether KWin shows legion's HDMI output (not off for energy saving, nor disabled)."""
    try:
        result = subprocess.run(["kscreen-doctor", "--dpms", "show"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return any("HDMI" in line and line.rstrip().endswith(": on") for line in result.stdout.splitlines())


def display_tv(*args: str) -> None:
    try:
        result = subprocess.run(["/usr/bin/python", DISPLAY_TV, *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        log(f"display-tv {' '.join(args)} failed: {error}")
        return
    if result.returncode != 0:
        log(f"display-tv {' '.join(args)} failed: {result.stderr.strip()[-300:]}")


def video_share(before: dict | None, now: dict) -> float | None:
    """The share of a core the video thread used between two readings, or None (no earlier one of the same thread)."""
    if not before or not before.get("video") or not now.get("video") or before["video"][0] != now["video"][0]:
        return None
    seconds = now["read_at"] - before["read_at"]
    if seconds <= 0:
        return None
    return (now["video"][1] - before["video"][1]) / CLOCK_TICKS / seconds


def restarted(previous_boot: float | None, boot: float) -> bool:
    """Whether the TV started again since the last reading (its uptime counted from a later time)."""
    return previous_boot is not None and boot - previous_boot > 120


def when(seconds: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(seconds))


class Watch:
    def __init__(self) -> None:
        self.boot: float | None = None
        self.last: dict | None = None
        self.answering: bool | None = None
        self.logged_at = 0.0
        self.connectors = connectors()
        self.address = TV
        self.picture_off: tuple[str, str] | None = None
        self.no_signal_since: float | None = None
        self.recovered_at: float | None = None  # While the TV has no picture from legion: the last recovery

    def check_signal(self) -> None:
        """Bring the TV's picture back when legion sends one the TV does not get (see the top of this file)."""
        state = read_signal(self.address)
        if state is None:
            return
        if state["picture_off"] and state["picture_off"] != self.picture_off:
            if self.picture_off is not None or state["picture_off"][0] == "start":
                log(f"TV: picture off {state['picture_off'][0]} at {state['picture_off'][1]}")
            self.picture_off = state["picture_off"]
        if not state["on_legion"] or state["video"] is None:
            self.no_signal_since = None
            return
        if state["video"]:
            self.no_signal_since = None
            if self.recovered_at is not None:
                self.recovered_at = None
                log("TV: a picture from legion again: back to the TV alone")
                display_tv("--signal")
            return
        if not legion_screen_on():
            self.no_signal_since = None  # Legion's screen is off on purpose: the TV has nothing to show
            return
        now = time.monotonic()
        if self.no_signal_since is None:
            self.no_signal_since = now
        if now - self.no_signal_since < NO_SIGNAL_SECONDS:
            return
        if self.recovered_at is not None and now - self.recovered_at < RECOVER_EVERY:
            return
        log(f"TV: no signal from legion for {now - self.no_signal_since:.0f} s: laptop panel on, HDMI link restarted")
        self.recovered_at = now
        display_tv("--no-signal", "--recover")

    def poll_tv(self, why: str = "") -> None:
        state = read_tv(self.address)
        if state is None:
            address = find_tv()
            if address and address != self.address:
                log(f"TV: found at {address} (no answer at {self.address})")
                self.address = address
                state = read_tv(address)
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
        share = video_share(self.last, state)
        self.last = state
        busy = (share is not None and share > BUSY_VIDEO) or 0 <= state["memory_kb"] < LOW_MEMORY_KB
        if busy or why or time.time() - self.logged_at >= QUIET_EVERY:
            mark = " BUSY" if busy else ""
            video = "video thread ?" if share is None else f"video thread {share:.0%} of a core"
            log(f"TV:{mark} {video}, {state['memory_kb'] // 1024} MB free, load {state['load']}{why}")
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
    next_signal = time.monotonic()
    settle_at = None
    while True:
        timeout = min(next_poll, next_signal, settle_at or next_poll) - time.monotonic()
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
        if time.monotonic() >= next_signal:
            next_signal = time.monotonic() + SIGNAL_POLL_SECONDS
            watch.check_signal()


if __name__ == "__main__":
    main()

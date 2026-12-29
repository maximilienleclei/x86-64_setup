#!/usr/bin/python
"""Keep the direct cable between the desktop and the legion at its full speed (config/system/llm_direct_link/).

Its two 2.5 Gb/s ports sometimes agree on 100 Mb/s instead, after a suspend: the LLM's split and the copies
between the machines then crawl, until the link is taken down and up again, which agrees on 2.5 Gb/s.
This does that: it follows the kernel's messages (journalctl --follow, no polling) and, each time the cable's
port comes up slower than FULL_MBPS, takes it down and up again. A cable that stays slow (a worn one, a port of
a lesser speed) is tried TRIES times, then left alone until it comes up at full speed once more, and the user is
told so (a notification in their session, once each time it stays slow). Both machines
run this: a slow link is looked at again a moment later, so that one's reset isn't undone by the other's.

x86-64-setup-direct-link-speed <interface>: the host's llm_direct_link interface (x86-64-setup-direct-link-speed@).
"""

import re
import subprocess
import sys
import time
from pathlib import Path

FULL_MBPS = 2500
TRIES = 3
SETTLE_S = 3  # Down this long before up again
USER = "max"  # Who is told when it stays slow
_SPEED = re.compile(r"\b(\d+(?:\.\d+)?)([MG])bps/")


def log(message: str):
    print(message, flush=True)


def speed_of(line: str, interface: str) -> int | None:
    """The Mb/s a kernel line says the interface came up at ("r8169 ...: enp6s0: Link is Up - 100Mbps/Full"), else None."""
    if f"{interface}: Link is Up" not in line:
        return None
    m = _SPEED.search(line)
    if m is None:
        return None
    return round(float(m.group(1)) * (1000 if m.group(2) == "G" else 1))


def notify(interface: str, mbps: int):
    """Tell the user, in their session, that the cable stays slow (no session: the journal's line only)."""
    subprocess.run(["systemd-run", f"--machine={USER}@.host", "--user", "--quiet", "--", "notify-send",
                    "--urgency=critical", "--app-name=Direct cable", "--icon=network-wired",
                    f"Direct cable stuck at {mbps} Mb/s",
                    f"{interface} didn't come back at {FULL_MBPS} Mb/s after {TRIES} resets: unplug the cable and plug it in again."],
                   check=False, capture_output=True)


def reset(interface: str):
    subprocess.run(["ip", "link", "set", "dev", interface, "down"], check=False)
    time.sleep(SETTLE_S)
    subprocess.run(["ip", "link", "set", "dev", interface, "up"], check=False)


class Watcher:
    def __init__(self, interface: str):
        self.interface = interface
        self.tries = 0

    def came_up(self, mbps: int) -> bool:
        """The link came up at this speed: true when it is reset for it."""
        if mbps >= FULL_MBPS:
            self.tries = 0
            return False
        # Both machines watch the cable: the other one's reset is seen here too, and may be done by now
        time.sleep(SETTLE_S)
        again = current_mbps(self.interface)
        if again is None or again >= FULL_MBPS:
            if again is not None:
                self.tries = 0
            return False
        mbps = again
        if self.tries >= TRIES:
            if self.tries == TRIES:
                log(f"{self.interface}: still at {mbps} Mb/s after {TRIES} tries, left so until it comes up at full speed")
                notify(self.interface, mbps)
                self.tries += 1
            return False
        self.tries += 1
        log(f"{self.interface}: up at {mbps} Mb/s, taken down and up again ({self.tries}/{TRIES})")
        reset(self.interface)
        return True


def current_mbps(interface: str) -> int | None:
    """Its speed now, if it is up (sysfs)."""
    folder = Path("/sys/class/net") / interface
    try:
        if (folder / "operstate").read_text().strip() != "up":
            return None
        return int((folder / "speed").read_text().strip())
    except (OSError, ValueError):
        return None


def main():
    interface = sys.argv[1]
    watcher = Watcher(interface)
    follow = subprocess.Popen(["journalctl", "--dmesg", "--follow", "--lines=0", "--output=cat"],
                              stdout=subprocess.PIPE, text=True)
    now = current_mbps(interface)  # Slow already when this starts
    if now is not None:
        watcher.came_up(now)
    for line in follow.stdout:
        mbps = speed_of(line, interface)
        if mbps is not None:
            watcher.came_up(mbps)
    sys.exit(follow.wait() or 1)  # journalctl ended: systemd starts this again


if __name__ == "__main__":
    main()

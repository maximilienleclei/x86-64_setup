#!/usr/bin/python
"""Restart Proton VPN's app when its connection hangs or waits too long, so that it connects again.

On 2026-12-09 the app started connecting at login and stayed "Connecting" for 41 minutes, with no
error and no retry, until it was reconnected by hand. With the permanent kill switch (settings.json:
nothing leaves outside the VPN) such a hang leaves the machine with no network at all.

On 2026-12-23 legion's Wi-Fi went silent for three hours. The app's reconnector tried again after
1, 2, 4, ... seconds, without limit: the try after 05:10 was 2 hours later, at 07:13, the network
back since 05:45. Between its tries the app's state is "Error", and the kill switch hides the network
coming back from it.

This follows the app's connection state in the journal (its own "CONN:STATE_CHANGED" lines, through
journalctl --follow; the last one at start). When that has been "Connecting" for HANG_SECONDS, or
"Error" for ERROR_SECONDS, with no line since, it restarts the app (its autostart unit), which
connects again at startup (connect_at_app_startup) and its reconnector starts again from 1 second:
at most once every COOLDOWN_SECONDS. A network that comes back is used within minutes. Any other
state, a disconnect by hand among them, it leaves alone. In between it sleeps: a timer set for the
deadline (wall clock, so a suspend counts) wakes it, or the app's next line. When journalctl stops,
so does this, and systemd starts it again (Restart=always). Its own lines are in
journalctl --user -t x86-64-setup-vpn-watchdog.
"""

import json
import os
import selectors
import subprocess
import sys
import time

APP_UNIT = "app-protonvpn@autostart.service"
JOURNAL = ["journalctl", "--user", "-t", "protonvpn", "-g", "CONN:STATE_CHANGED", "-o", "json", "--no-pager"]
HANG_SECONDS = 120
ERROR_SECONDS = 300
COOLDOWN_SECONDS = 300
LIMITS = {"Connecting": HANG_SECONDS, "Error": ERROR_SECONDS}


def log(message: str) -> None:
    print(message, flush=True)


def last_state() -> tuple[str, float, str] | None:
    """The app's last connection state, when it was logged and its journal cursor, or None."""
    try:
        result = subprocess.run([*JOURNAL, "-n", "1"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in reversed(result.stdout.splitlines()):
        if (found := entry_state(line)) is not None:
            return found
    return None


def entry_state(line: bytes) -> tuple[str, float, str] | None:
    """The state, time and cursor of one journal entry in journalctl's JSON, or None."""
    try:
        entry = json.loads(line)
        message = entry.get("MESSAGE")
        logged_at = int(entry["__REALTIME_TIMESTAMP"]) / 1e6
        cursor = entry["__CURSOR"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(message, str) or (state := parse(message, logged_at)) is None:
        return None
    return *state, cursor


def parse(message: str, logged_at: float) -> tuple[str, float] | None:
    """The state named in one of the app's "CONN:STATE_CHANGED | <state>" lines."""
    if "CONN:STATE_CHANGED |" not in message:
        return None
    state = message.rsplit("CONN:STATE_CHANGED |", 1)[1].strip()
    return state.split(" (", 1)[0], logged_at


def restart_due(state: tuple[str, float] | None, restarted_at: float) -> float | None:
    """When the app, connecting or waiting after an error to try again, is to be restarted, or None."""
    limit = LIMITS.get(state[0]) if state is not None else None
    if limit is None:
        return None
    return max(state[1] + limit, restarted_at + COOLDOWN_SECONDS)


def main() -> int:
    last = last_state()
    state = last[:2] if last is not None else None
    since = [f"--after-cursor={last[2]}"] if last is not None else ["--lines=0"]
    journal = subprocess.Popen([*JOURNAL, "--follow", *since], stdout=subprocess.PIPE)
    timer = os.timerfd_create(time.CLOCK_REALTIME, flags=os.TFD_CLOEXEC)
    selector = selectors.DefaultSelector()
    selector.register(journal.stdout, selectors.EVENT_READ)
    selector.register(timer, selectors.EVENT_READ)
    restarted_at = 0.0
    pending = b""
    while True:
        now = time.time()
        due = restart_due(state, restarted_at)
        if due is not None and now >= due:
            doing = "connecting" if state[0] == "Connecting" else "waiting to try again"
            log(f"Proton VPN has been {doing} since {time.strftime('%H:%M:%S', time.localtime(state[1]))}: "
                "restarting it")
            subprocess.run(["systemctl", "--user", "restart", APP_UNIT], check=False)
            restarted_at = now
            due = restart_due(state, restarted_at)
        os.timerfd_settime(timer, flags=os.TFD_TIMER_ABSTIME, initial=due or 0)  # 0: no deadline
        for key, _ in selector.select():
            if key.fileobj == timer:
                os.read(timer, 8)
                continue
            chunk = os.read(journal.stdout.fileno(), 65536)
            if not chunk:
                log(f"journalctl stopped ({journal.wait()}): stopping, to be started again")
                return 1
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                if (found := entry_state(line)) is not None:
                    state = found[:2]


if __name__ == "__main__":
    sys.exit(main())

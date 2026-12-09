#!/usr/bin/python
"""Restart Proton VPN's app when its connection hangs, so that it connects again.

On 2026-12-09 the app started connecting at login and stayed "Connecting" for 41 minutes, with no
error and no retry, until it was reconnected by hand. With the permanent kill switch (settings.json:
nothing leaves outside the VPN) such a hang leaves the machine with no network at all.

Every 30 seconds this reads the app's last connection state from the journal (its own
"CONN:STATE_CHANGED" lines). When that has been "Connecting" for HANG_SECONDS, it restarts the app
(its autostart unit), which connects again at startup (connect_at_app_startup): at most once every
COOLDOWN_SECONDS. Any other state, a disconnect by hand among them, it leaves alone. Its own lines
are in journalctl --user -t x86-64-setup-vpn-watchdog.
"""

import json
import subprocess
import time

APP_UNIT = "app-protonvpn@autostart.service"
POLL_SECONDS = 30
HANG_SECONDS = 120
COOLDOWN_SECONDS = 300


def log(message: str) -> None:
    print(message, flush=True)


def last_state() -> tuple[str, float] | None:
    """The app's last connection state and when it was logged (seconds since the epoch), or None."""
    try:
        result = subprocess.run(
            ["journalctl", "--user", "-t", "protonvpn", "-g", "CONN:STATE_CHANGED", "-n", "1", "-o", "json",
             "--no-pager"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in reversed(result.stdout.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        return parse(entry.get("MESSAGE", ""), int(entry["__REALTIME_TIMESTAMP"]) / 1e6)
    return None


def parse(message: str, logged_at: float) -> tuple[str, float] | None:
    """The state named in one of the app's "CONN:STATE_CHANGED | <state>" lines."""
    if "CONN:STATE_CHANGED |" not in message:
        return None
    state = message.rsplit("CONN:STATE_CHANGED |", 1)[1].strip()
    return state.split(" (", 1)[0], logged_at


def hung(state: tuple[str, float] | None, now: float) -> bool:
    """Whether the app has been connecting for too long."""
    return state is not None and state[0] == "Connecting" and now - state[1] >= HANG_SECONDS


def main() -> None:
    restarted_at = 0.0
    while True:
        state = last_state()
        now = time.time()
        if hung(state, now) and now - restarted_at >= COOLDOWN_SECONDS:
            log(f"Proton VPN has been connecting since {time.strftime('%H:%M:%S', time.localtime(state[1]))}: "
                "restarting it")
            subprocess.run(["systemctl", "--user", "restart", APP_UNIT], check=False)
            restarted_at = now
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

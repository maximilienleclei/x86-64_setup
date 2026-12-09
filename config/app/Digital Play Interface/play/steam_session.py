"""The Steam client around a game that plays online through it (play/config.py):

    steam_session.py start <steam wrapper>   Steam running and logged on: started
                                              silently (no window) if it wasn't
    steam_session.py stop <steam wrapper>    closed again, if start opened it

The game reaches the running Steam itself (x86-64_setup's Proton sandbox,
x86-64-setup-proton-steam): Steam has no library entry for it and learns of it
only while it runs. Steam's sandbox keeps its home in STEAM_HOME (config/app/Steam/Steam.sh).
Standard library only: it runs in the game's start command.
"""

import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

STEAM_HOME = Path("/home/max/app/Steam")
PID_FILE = STEAM_HOME / ".steam/steam.pid"
CONNECTION_LOG = STEAM_HOME / ".local/share/Steam/logs/connection_log.txt"
# Set while Steam runs because start opened it (stop closes it then)
STARTED_MARKER = Path.home() / ".local/state/digital_play_interface/steam_started"
WAIT_S = 120
POLL_S = 0.5

# Steam's answer to its log-on ("[Logged On, ...] ... RecvMsgClientLogOnResponse() : processing complete")
_LOGGED_ON = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[Logged On\b.*RecvMsgClientLogOnResponse")


def running() -> bool:
    """The Steam client of STEAM_HOME runs (its pid file names a live steam process)."""
    try:
        pid = int(PID_FILE.read_text().strip())
        return b"steam" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except (OSError, ValueError):
        return False


def logged_on_since(since: datetime) -> bool:
    try:
        lines = CONNECTION_LOG.read_text(errors="replace").splitlines()[-200:]
    except OSError:
        return False
    for line in reversed(lines):
        m = _LOGGED_ON.match(line)
        if m and datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") >= since:
            return True
    return False


def start(wrapper: str, wait_s: float = WAIT_S) -> int:
    if running():
        return 0
    since = datetime.now().replace(microsecond=0)
    print("Starting Steam (silently) for this game...", flush=True)
    # Under a shell that stays: Steam's sandbox dies with its parent (bwrap
    # --die-with-parent), and this script exits once Steam is up
    subprocess.Popen(["/bin/sh", "-c", '"$0" -silent; :', wrapper], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    STARTED_MARKER.parent.mkdir(parents=True, exist_ok=True)
    STARTED_MARKER.write_text(f"{since.isoformat()}\n")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if running() and logged_on_since(since):
            print("Steam is logged on.", flush=True)
            return 0
        time.sleep(POLL_S)
    print(f"Steam didn't log on within {wait_s:.0f} s: starting the game anyway.", flush=True)
    return 0


def stop(wrapper: str) -> int:
    if not STARTED_MARKER.exists():
        return 0
    STARTED_MARKER.unlink(missing_ok=True)
    if running():
        print("Closing Steam (opened for this game).", flush=True)
        try:
            subprocess.run([wrapper, "-shutdown"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("start", "stop"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return (start if argv[1] == "start" else stop)(argv[2])
    except Exception as e:  # noqa: BLE001 (Never keep the game from starting)
        print(f"steam session: {e}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    os.umask(0o022)
    sys.exit(main(sys.argv))

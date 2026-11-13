"""Dropbox sync status monitor (talks to the Dropbox daemon's command socket)."""

import logging
import socket
import threading
import time
from enum import Enum, auto
from pathlib import Path
from typing import Callable

log = logging.getLogger("save.dropbox")

# Dropbox runs with a remapped HOME (~/app/Dropbox), so check there first
SOCKET_CANDIDATES = [
    Path.home() / "app" / "Dropbox" / ".dropbox" / "command_socket",
    Path.home() / ".dropbox" / "command_socket",
]


def _socket_path() -> Path | None:
    for path in SOCKET_CANDIDATES:
        if path.exists():
            return path
    return None


class SyncStatus(Enum):
    OK = auto()
    SYNC = auto()
    PAUSED = auto()
    ERROR = auto()
    OFFLINE = auto()
    UNKNOWN = auto()


def is_available() -> bool:
    """Check if the Dropbox daemon's command socket exists."""
    return _socket_path() is not None


def _parse_status(text: str) -> SyncStatus:
    text = text.strip().lower()
    if not text:
        return SyncStatus.UNKNOWN
    if text.startswith("up to date"):
        return SyncStatus.OK
    if "paused" in text:  # "Paused", "Syncing paused" (checked before the "sync" keywords)
        return SyncStatus.PAUSED
    if "isn't running" in text or "not running" in text:
        return SyncStatus.OFFLINE
    if any(w in text for w in ("sync", "index", "download", "upload", "connect", "starting", "prepar", "scan")):
        return SyncStatus.SYNC
    if any(w in text for w in ("error", "can't", "unable", "couldn't")):
        return SyncStatus.ERROR
    return SyncStatus.UNKNOWN


def get_status() -> SyncStatus:
    """Query the Dropbox daemon for its current status."""
    socket_path = _socket_path()
    if socket_path is None:
        return SyncStatus.OFFLINE
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(str(socket_path))
            sock.sendall(b"get_dropbox_status\ndone\n")
            data = b""
            while not data.endswith(b"done\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
    except socket.timeout:
        return SyncStatus.UNKNOWN
    except OSError:
        return SyncStatus.OFFLINE

    # Reply format: "ok\nstatus\t<text>\ndone\n"
    for line in data.decode(errors="replace").splitlines():
        if line.startswith("status\t"):
            return _parse_status(line.split("\t", 1)[1])
    return SyncStatus.UNKNOWN


class StatusPoller:
    """Background poller for Dropbox status."""

    def __init__(self, on_status_change: Callable[[SyncStatus], None]):
        self._on_status_change = on_status_change
        self._running = False
        self._thread: threading.Thread | None = None
        self._poll_interval = 1.0
        self._current_status: SyncStatus | None = None  # None: not asked yet (the first answer is always reported)

    @property
    def current_status(self) -> SyncStatus:
        return self._current_status or SyncStatus.UNKNOWN

    def set_poll_interval(self, seconds: float):
        self._poll_interval = seconds

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _poll_loop(self):
        log.info(f"Dropbox poller started")
        while self._running:
            status = get_status()

            if status != self._current_status:
                log.info(f"Dropbox status: {self.current_status.name} -> {status.name}")
                self._current_status = status
                try:
                    self._on_status_change(status)
                except Exception as e:
                    log.warning(f"Status change callback failed: {e}")

            elapsed = 0.0
            while elapsed < self._poll_interval and self._running:
                time.sleep(0.1)
                elapsed += 0.1

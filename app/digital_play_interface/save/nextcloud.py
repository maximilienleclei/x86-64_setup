"""Nextcloud sync status monitor."""

import logging
import os
import socket
import threading
import time
from enum import Enum, auto
from pathlib import Path
from typing import Callable

log = logging.getLogger("save.nextcloud")

SOCKET_PATH = Path(__file__).resolve().parent.parent / ".nextcloud_socket" / "socket"
CONFIG_PATH = Path.home() / "local" / "app" / "Nextcloud" / ".config" / "Nextcloud" / "nextcloud.cfg"


class SyncStatus(Enum):
    OK = auto()
    SYNC = auto()
    PAUSED = auto()
    ERROR = auto()
    OFFLINE = auto()
    UNKNOWN = auto()


def is_available() -> bool:
    """Check if Nextcloud socket is available."""
    return SOCKET_PATH.exists()


def _is_paused() -> bool:
    try:
        if CONFIG_PATH.exists():
            return "paused=true" in CONFIG_PATH.read_text()
    except OSError:
        pass
    return False


def _parse_status(state: str) -> SyncStatus:
    state = state.upper()
    if state in ("OK", "NOP"):
        return SyncStatus.OK
    elif state in ("SYNC", "SYNCING", "EVAL", "EVALUATING", "PROPAGATE", "NEW"):
        return SyncStatus.SYNC
    elif state == "PAUSED":
        return SyncStatus.PAUSED
    elif state == "ERROR":
        return SyncStatus.ERROR
    return SyncStatus.UNKNOWN


def get_status(sync_folder: str) -> SyncStatus:
    """Query Nextcloud socket for current status."""
    if not SOCKET_PATH.exists():
        return SyncStatus.OFFLINE

    if _is_paused():
        return SyncStatus.PAUSED

    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(1)
        sock.connect(str(SOCKET_PATH))

        try:
            sock.recv(4096)
        except socket.timeout:
            pass

        sock.send(f"RETRIEVE_FOLDER_STATUS:{sync_folder}\n".encode())

        try:
            response = sock.recv(4096).decode().strip()
        except socket.timeout:
            sock.close()
            return SyncStatus.UNKNOWN

        sock.close()

        if response.startswith("STATUS:"):
            parts = response.split(":", 2)
            if len(parts) >= 2:
                return _parse_status(parts[1])

        return SyncStatus.UNKNOWN
    except (socket.error, OSError):
        return SyncStatus.OFFLINE


class StatusPoller:
    """Background poller for Nextcloud status."""

    def __init__(self, sync_folder: str, on_status_change: Callable[[SyncStatus], None]):
        self._sync_folder = sync_folder
        self._on_status_change = on_status_change
        self._running = False
        self._thread: threading.Thread | None = None
        self._poll_interval = 1.0
        self._current_status = SyncStatus.UNKNOWN

    @property
    def current_status(self) -> SyncStatus:
        return self._current_status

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
        log.info(f"Nextcloud poller started (folder={self._sync_folder})")
        while self._running:
            status = get_status(self._sync_folder)

            if status != self._current_status:
                log.info(f"Nextcloud status: {self._current_status.name} -> {status.name}")
                self._current_status = status
                try:
                    self._on_status_change(status)
                except Exception as e:
                    log.warning(f"Status change callback failed: {e}")

            elapsed = 0.0
            while elapsed < self._poll_interval and self._running:
                time.sleep(0.1)
                elapsed += 0.1

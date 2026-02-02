"""Nextcloud sync status monitor via socket IPC."""

import logging
import os
import socket
from enum import Enum, auto
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QThread, pyqtSignal, QTimer

log = logging.getLogger("launcher.nextcloud")


class SyncStatus(Enum):
    """Nextcloud sync status states."""
    OK = auto()       # Fully synced
    SYNC = auto()     # Currently syncing
    PAUSED = auto()   # Sync paused
    ERROR = auto()    # Sync error
    OFFLINE = auto()  # Not connected / client not running
    UNKNOWN = auto()  # Unknown state


class _StatusPoller(QThread):
    """Background thread that polls Nextcloud status."""

    status_polled = pyqtSignal(SyncStatus)

    SOCKET_PATH = Path(f"/run/user/{os.getuid()}/Nextcloud/socket")
    CONFIG_PATH = Path.home() / ".config" / "Nextcloud" / "nextcloud.cfg"

    def __init__(self, sync_folder: str, parent=None):
        super().__init__(parent)
        self._sync_folder = sync_folder
        self._running = False
        self._poll_interval = 2.0  # seconds

    def set_poll_interval(self, seconds: float):
        self._poll_interval = seconds

    def run(self):
        """Thread main loop - polls status periodically."""
        self._running = True
        while self._running:
            status = self._get_status()
            self.status_polled.emit(status)
            # Sleep in small increments so we can stop quickly
            elapsed = 0.0
            while elapsed < self._poll_interval and self._running:
                self.msleep(100)
                elapsed += 0.1

    def stop(self):
        """Signal thread to stop."""
        self._running = False

    def _is_paused(self) -> bool:
        """Check if sync is paused by reading config file."""
        try:
            if not self.CONFIG_PATH.exists():
                return False
            content = self.CONFIG_PATH.read_text()
            # Look for paused=true in any folder section
            return "paused=true" in content
        except OSError:
            return False

    def _get_status(self) -> SyncStatus:
        """Query Nextcloud socket for status."""
        if not self.SOCKET_PATH.exists():
            return SyncStatus.OFFLINE

        # Check if paused first (from config file)
        if self._is_paused():
            return SyncStatus.PAUSED

        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(1)  # Short timeout
            sock.connect(str(self.SOCKET_PATH))

            # Read initial registration message
            try:
                sock.recv(4096)
            except socket.timeout:
                pass

            # Request folder status
            sock.send(f"RETRIEVE_FOLDER_STATUS:{self._sync_folder}\n".encode())

            try:
                response = sock.recv(4096).decode().strip()
            except socket.timeout:
                sock.close()
                return SyncStatus.UNKNOWN

            sock.close()

            # Parse response: STATUS:<state>:<path>
            if response.startswith("STATUS:"):
                parts = response.split(":", 2)
                if len(parts) >= 2:
                    state = parts[1].upper()
                    return self._parse_status(state)

            return SyncStatus.UNKNOWN

        except (socket.error, OSError) as e:
            log.debug(f"Nextcloud socket error: {e}")
            return SyncStatus.OFFLINE

    @staticmethod
    def _parse_status(state: str) -> SyncStatus:
        """Parse status string to SyncStatus enum."""
        state = state.upper()
        if state == "OK":
            return SyncStatus.OK
        elif state in ("SYNC", "SYNCING"):
            return SyncStatus.SYNC
        elif state in ("PAUSED", "NOP"):
            return SyncStatus.PAUSED
        elif state == "ERROR":
            return SyncStatus.ERROR
        else:
            log.debug(f"Unknown Nextcloud status: {state}")
            return SyncStatus.UNKNOWN


class NextcloudMonitor(QObject):
    """Monitors Nextcloud sync status via socket.

    Signals:
        status_changed(SyncStatus): Emitted when sync status changes.
    """

    status_changed = pyqtSignal(SyncStatus)

    def __init__(self, sync_folder: Optional[str] = None, parent=None):
        super().__init__(parent)
        self._sync_folder = sync_folder or str(Path.home() / "Nextcloud")
        self._current_status = SyncStatus.UNKNOWN
        self._poller: _StatusPoller | None = None

    @property
    def current_status(self) -> SyncStatus:
        """Current sync status."""
        return self._current_status

    @property
    def is_available(self) -> bool:
        """Whether Nextcloud socket is available."""
        return _StatusPoller.SOCKET_PATH.exists()

    def start(self, poll_interval_ms: int = 2000):
        """Start monitoring Nextcloud status.

        Args:
            poll_interval_ms: How often to poll status (default 2 seconds)
        """
        if self._poller is not None:
            return  # Already running

        self._poller = _StatusPoller(self._sync_folder, self)
        self._poller.set_poll_interval(poll_interval_ms / 1000.0)
        self._poller.status_polled.connect(self._on_status_polled)
        self._poller.start()
        log.info(f"Nextcloud monitor started (interval={poll_interval_ms}ms)")

    def stop(self):
        """Stop monitoring."""
        if self._poller is not None:
            self._poller.stop()
            self._poller.wait(2000)  # Wait up to 2 seconds
            self._poller = None
            log.info("Nextcloud monitor stopped")

    def _on_status_polled(self, status: SyncStatus):
        """Handle status from poller thread."""
        if status != self._current_status:
            old_status = self._current_status
            self._current_status = status
            log.debug(f"Nextcloud status changed: {old_status.name} -> {status.name}")
            self.status_changed.emit(status)

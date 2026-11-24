"""Proton Drive through its client's `pdfs` command (x86-64_setup, config/proton_drive/): the
sync status, what is kept on this machine (pinned), sizes. Blocking: off the UI thread."""

import json
import logging
import subprocess
import threading
from enum import Enum, auto
from typing import Callable

import paths

log = logging.getLogger("save.proton_drive")


class SyncStatus(Enum):
    OK = auto()
    SYNC = auto()
    PAUSED = auto()
    ERROR = auto()
    OFFLINE = auto()
    UNKNOWN = auto()


class ProtonDriveError(Exception):
    """The client isn't there, isn't signed in or refused a command."""


def pdfs(*args: str, timeout: float = 60) -> str:
    """One `pdfs` command's output."""
    try:
        r = subprocess.run(["pdfs", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProtonDriveError(f"Proton Drive didn't answer: {e}")
    if r.returncode != 0:
        raise ProtonDriveError((r.stderr or r.stdout).strip().splitlines()[-1:] and
                               (r.stderr or r.stdout).strip().splitlines()[-1] or "Proton Drive refused")
    return r.stdout


def query(*args: str, timeout: float = 60) -> dict:
    """One `pdfs --json` command's answer."""
    try:
        return json.loads(pdfs("--json", *args, timeout=timeout))
    except ValueError as e:
        raise ProtonDriveError(f"Proton Drive's answer isn't understood: {e}")


def is_mounted() -> bool:
    return paths.CLOUD_ROOT.is_mount()


def _parse_status(answer: dict) -> SyncStatus:
    mount = answer.get("mount")
    if not mount:
        return SyncStatus.OFFLINE
    if mount.get("session_expired") or mount.get("failing_ops") or mount.get("parked_uploads"):
        return SyncStatus.ERROR
    if mount.get("paused"):
        return SyncStatus.PAUSED
    if not mount.get("online", True):
        return SyncStatus.OFFLINE
    return SyncStatus.SYNC if mount.get("pending_changes") or mount.get("pending_uploads") else SyncStatus.OK


def get_status() -> SyncStatus:
    try:
        return _parse_status(query("status", timeout=10))
    except ProtonDriveError:
        return SyncStatus.OFFLINE


class StatusPoller:
    """Background poller for Proton Drive's status."""

    def __init__(self, on_status_change: Callable[[SyncStatus], None]):
        self._on_status_change = on_status_change
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._poll_interval = 5.0  # A process per question
        self._current_status: SyncStatus | None = None  # None: not asked yet (the first answer is always reported)

    @property
    def current_status(self) -> SyncStatus:
        return self._current_status or SyncStatus.UNKNOWN

    def set_poll_interval(self, seconds: float):
        self._poll_interval = seconds

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _poll_loop(self):
        while not self._stop.is_set():
            status = get_status()
            if status != self._current_status:
                log.info(f"Proton Drive status: {self.current_status.name} -> {status.name}")
                self._current_status = status
                try:
                    self._on_status_change(status)
                except Exception as e:
                    log.warning(f"Status change callback failed: {e}")
            self._stop.wait(self._poll_interval)

#!/usr/bin/env python3
"""Put on the desktop clipboard what the Pixel's profiles copy.

KDE Connect on Android sends a copy only if it may read the system log, and
Android lets only the Pixel's Owner profile answer that permission prompt. The
Clip Send app (AArch64_setup, clipsend/) works around it, through here:

1. Clip Send in Owner reads the log and posts "profile N copied" (/copied).
2. Clip Send in profile N waits for that notice (/wait/N), then reads its
   clipboard (from the front, as Android requires) and posts the text
   (/clipboard). The phone can't pass the notice itself: apps of different
   profiles can't reach each other.
3. x86-64-setup-clipboard-relay sends the text to every KDE Connect device,
   as for any other copy.

A copy that KDE Connect wrote on the phone a moment after the relay sent it
is a copy for Android too: its notice is dropped, so it is not sent back.

Listens on the tailnet only: WireGuard encrypts the text and Headscale's ACL
lets only the desktop's own devices reach the port. The posts carry an HMAC of
their time and body under a key shared with the app, and the waits a token
derived from it, because every other app of a profile can reach the port too.
"""

import hashlib
import hmac
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY_PATH = "/etc/x86-64-setup/clipboard_push.key"
# Written by x86-64-setup-clipboard-relay each time it sends a copy.
SENT_PATH = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"), "x86-64-setup-clipboard-relay.sent"
)
ADDRESS = ("100.64.0.1", 1765)
MAX_BYTES = 1 << 20
MAX_AGE_MS = 120_000
# A notice this soon after the relay sent a copy is KDE Connect's write.
ECHO_MS = 3000
# A notice nobody waits for this long is stale: dropped.
NOTICE_MS = 3000
WAIT_S = 50

_seen: dict[str, float] = {}


def valid(key: bytes, stamp: str, body: bytes, mac: str, now_ms: int) -> bool:
    """True for a fresh request signed with the key, never seen before."""
    if not stamp.isdigit() or abs(now_ms - int(stamp)) > MAX_AGE_MS:
        return False
    expected = hmac.new(key, stamp.encode() + b"\n" + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac):
        return False
    # A replayed request (same signature) is refused while it is fresh.
    for old, at in list(_seen.items()):
        if now_ms - at > MAX_AGE_MS:
            del _seen[old]
    if mac in _seen:
        return False
    _seen[mac] = now_ms
    return True


def wait_token(key: bytes) -> str:
    """What Clip Send shows to wait for notices (Config.triggerToken)."""
    return hmac.new(key, b"trigger\n", hashlib.sha256).hexdigest()


def sent_ago(path: str, now_ms: int) -> int:
    """Milliseconds since the relay last sent a copy (very large if never)."""
    try:
        with open(path) as file:
            return max(0, now_ms - int(file.read().strip()))
    except (OSError, ValueError):
        return 1 << 40


class Notices:
    """The latest copy notice of each profile, for its waiting Clip Send."""

    def __init__(self) -> None:
        self._at: dict[int, float] = {}
        self._changed = threading.Condition()

    def post(self, profile: int) -> None:
        with self._changed:
            self._at[profile] = time.monotonic()
            self._changed.notify_all()

    def wait(self, profile: int, timeout: float) -> bool:
        """True when a notice for the profile arrives within the timeout."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                at = self._at.pop(profile, None)
                if at is not None and time.monotonic() - at <= NOTICE_MS / 1000:
                    return True
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._changed.wait(left)


class Handler(BaseHTTPRequestHandler):
    key = b""
    notices = Notices()

    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        match = re.fullmatch(r"/wait/(\d+)", self.path)
        if not match:
            self.send_error(404)
            return
        if not hmac.compare_digest(
            self.headers.get("X-Clip-Token", ""), wait_token(self.key)
        ):
            self.send_error(403)
            return
        copied = self.notices.wait(int(match.group(1)), WAIT_S)
        self.send_response(200 if copied else 204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802 (http.server's naming)
        length = int(self.headers.get("Content-Length") or 0)
        if self.path not in ("/clipboard", "/copied") or not 0 < length <= MAX_BYTES:
            self.send_error(400)
            return
        body = self.rfile.read(length)
        now_ms = int(time.time() * 1000)
        if not valid(
            self.key,
            self.headers.get("X-Clip-Time", ""),
            body,
            self.headers.get("X-Clip-Mac", ""),
            now_ms,
        ):
            self.send_error(403)
            return
        if self.path == "/clipboard":
            subprocess.run(["wl-copy"], input=body, check=False)
        elif body.strip().isdigit() and sent_ago(SENT_PATH, now_ms) > ECHO_MS:
            self.notices.post(int(body.strip()))
        self.send_response(204)
        self.end_headers()


def main() -> None:
    with open(KEY_PATH) as file:
        Handler.key = bytes.fromhex(file.read().strip())
    ThreadingHTTPServer(ADDRESS, Handler).serve_forever()


if __name__ == "__main__":
    main()

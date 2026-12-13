#!/usr/bin/env python3
"""adb Tunnel's relay: the Pixel's adb on this desktop's localhost:15555, wherever
the phone is and whichever profile is in front.

The phone side is the adb Tunnel app (AArch64_setup, `adb Tunnel/`), in profile
20, the only one on the tailnet. adb can't reach the phone itself: Proton VPN's
lockdown in the other profiles keeps the home network out, and a VPN carries
only its own profile's apps, so adbd (the system's) answers nothing that comes
in through profile 20's Tailscale. An app of profile 20 can reach out, though,
and reach adbd on the phone's own loopback: so the app comes here.

- The app keeps one connection here waiting (a standby), which this relay
  sends a keepalive byte every KEEPALIVE_S; a new one replaces the one before.
- adb connecting to localhost:15555 gets the standby: this relay sends it GO,
  the app connects it to adbd (127.0.0.1:5555 on the phone) and opens the next
  standby, and the bytes flow both ways until either end closes.
- No standby yet: adb's connection waits up to WAIT_S for one, then closes.

Listens for the phone on the tailnet address only (port 1767), as Pi Remote's
hub (1766) and KRDP do, and for adb on 127.0.0.1 only. Behind Clipboard Sync's
certificates: TLS 1.3 with the hub's certificate, which the app pins, and a
client certificate from Clipboard Sync's authority (config/app/Clipboard Sync/
clipboard_sync_device_cert.sh), accepted only while its name is listed in
~/app/adb Tunnel/devices, a list of its own.
"""

import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

TLS_CERT = "/etc/x86-64-setup/clipboard_sync_tls.crt"
TLS_KEY = "/etc/x86-64-setup/clipboard_sync_tls.key"
CA_CERT = "/etc/x86-64-setup/clipboard_sync_ca.crt"
DEVICES = Path("/home/max/app/adb Tunnel/devices")
PORT = 1767
ADB = ("127.0.0.1", 15555)
GO = b"g"
KEEPALIVE = b"k"
KEEPALIVE_S = 60.0  # The app gives up on a standby silent for 3 of them
WAIT_S = 10.0
HANDSHAKE_S = 15.0


def log(message: str) -> None:
    print(message, flush=True)


def device_allowed(name: str | None, path: Path = DEVICES) -> bool:
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return False
    return name is not None and name in {line.strip() for line in lines if not line.startswith("#")}


def certificate_name(certificate: dict | None) -> str | None:
    for rdn in (certificate or {}).get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return None


def keep_alive(sock: socket.socket) -> None:
    """Notice a phone gone mid-transfer (lost network, profile stopped)."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, option):
            sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)


def close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        pass


def pipe(a: socket.socket, b: socket.socket) -> None:
    """Copy both ways until either end closes; then close both."""

    def copy(source: socket.socket, target: socket.socket) -> None:
        try:
            while data := source.recv(65536):
                target.sendall(data)
        except OSError:
            pass
        close(a)
        close(b)

    other = threading.Thread(target=copy, args=(b, a), daemon=True)
    other.start()
    copy(a, b)
    other.join()


class Relay:
    def __init__(self, tls: ssl.SSLContext, devices: Path = DEVICES,
                 keepalive_s: float = KEEPALIVE_S, wait_s: float = WAIT_S) -> None:
        self.tls = tls
        self.devices = devices
        self.keepalive_s = keepalive_s
        self.wait_s = wait_s
        self.standby: ssl.SSLSocket | None = None
        self.changed = threading.Condition()

    # The phone's side

    def serve_phone(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, address = listener.accept()
            except OSError:
                return  # The listener closed
            threading.Thread(target=self.phone_connected, args=(sock, address), daemon=True).start()

    def phone_connected(self, sock: socket.socket, address) -> None:
        sock.settimeout(HANDSHAKE_S)
        try:
            conn = self.tls.wrap_socket(sock, server_side=True)
        except (OSError, ssl.SSLError) as error:
            log(f"{address[0]}: refused in the handshake ({error})")
            close(sock)
            return
        name = certificate_name(conn.getpeercert())
        if not device_allowed(name, self.devices):
            log(f"{address[0]}: {name} isn't in {self.devices}: refused")
            close(conn)
            return
        conn.settimeout(None)
        keep_alive(conn)
        with self.changed:
            if self.standby is not None:
                close(self.standby)
            self.standby = conn
            self.changed.notify_all()

    def ping_forever(self) -> None:
        """Keep the standby's path open (NAT, Tailscale) and drop a dead one."""
        while True:
            time.sleep(self.keepalive_s)
            with self.changed:
                if self.standby is None:
                    continue
                try:
                    self.standby.sendall(KEEPALIVE)
                except OSError:
                    close(self.standby)
                    self.standby = None

    def take_standby(self) -> ssl.SSLSocket | None:
        with self.changed:
            self.changed.wait_for(lambda: self.standby is not None, timeout=self.wait_s)
            conn, self.standby = self.standby, None
            return conn

    # adb's side

    def serve_adb(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, _ = listener.accept()
            except OSError:
                return  # The listener closed
            threading.Thread(target=self.adb_connected, args=(sock,), daemon=True).start()

    def adb_connected(self, sock: socket.socket) -> None:
        conn = self.take_standby()
        if conn is None:
            log("adb: no phone waiting: closed")
            close(sock)
            return
        try:
            conn.sendall(GO)
        except OSError:
            close(conn)
            close(sock)
            return
        log(f"adb: relayed to {certificate_name(conn.getpeercert())}")
        pipe(sock, conn)


def tailnet_address() -> str:
    """This machine's tailnet IPv4; Tailscale may come up after the session,
    so wait a minute for it, then fail (the unit tries again)."""
    for _ in range(60):
        out = subprocess.run(
            ["ip", "-o", "-4", "addr", "show", "dev", "tailscale0"], capture_output=True, text=True
        ).stdout.split()
        if "inet" in out:
            return out[out.index("inet") + 1].split("/")[0]
        time.sleep(1)
    sys.exit("No tailnet address (tailscale0): adb Tunnel's relay not started")


def server_context(cert: str = TLS_CERT, key: str = TLS_KEY, ca: str = CA_CERT) -> ssl.SSLContext:
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(cert, key)
    tls.load_verify_locations(ca)
    tls.verify_mode = ssl.CERT_REQUIRED
    return tls


def main() -> None:
    relay = Relay(server_context())
    phones = socket.create_server((tailnet_address(), PORT))
    adb = socket.create_server(ADB)
    threading.Thread(target=relay.serve_phone, args=(phones,), daemon=True).start()
    threading.Thread(target=relay.ping_forever, daemon=True).start()
    log(f"Waiting for the phone on {phones.getsockname()[0]}:{PORT}, for adb on {ADB[0]}:{ADB[1]}")
    relay.serve_adb(adb)


if __name__ == "__main__":
    main()

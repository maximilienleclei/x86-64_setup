#!/usr/bin/python
"""The port Proton VPN forwards, given to Nicotine+ or qBittorrent.

Proton VPN forwards one port, another one with each connection. Only one
program can listen on it: Nicotine+ while it is connected, qBittorrent while
it is disconnected or closed. Where qBittorrent has a tunnel of its own (the
desktop: config/app/qBittorrent/tunnel.sh), that tunnel forwards it another:
the main connection's is Nicotine+'s alone.

  nicotine <config> [--at-login]
                         Nicotine+'s launcher, before it starts (at login:
                         disconnected)
  watch                  Nicotine+'s output, from its launcher
  qbittorrent <conf>     qBittorrent's launcher, before it starts
  run                    the user service: keeps qBittorrent's port current
  tunnel                 the same, in qBittorrent's own tunnel

Nicotine+ closes its port when it disconnects. Told to connect again while
qBittorrent has the port, it says so and tries again after a few seconds:
``watch`` sees that and qBittorrent lets go. A running Nicotine+ cannot be told
another port: a notification asks to restart it. A running qBittorrent can, through its web interface, which
listens on this machine only and has a new random password at each start. The
sandboxed apps share the network, not the file with that password.
"""

import base64
import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

GATEWAY = ("10.2.0.1", 5351)  # Proton VPN's, inside the tunnel (NAT-PMP)
WEBUI = "http://127.0.0.1:8085"
DEFAULT_PORT = 8263  # qBittorrent's while the forwarded one is Nicotine+'s
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"))
PASSWORD_FILE = RUNTIME / "x86-64-setup-qbittorrent"
WANTED = RUNTIME / "x86-64-setup-nicotine-port"  # Touched when Nicotine+ wants the port
STARTED = RUNTIME / "x86-64-setup-nicotine-started"  # The port it was started with
WANTED_FOR = 120  # Seconds it has to connect
INTERVAL = 10
REFUSED_WAIT = 3600  # qBittorrent's ban of an address after refused logins
CANNOT_LISTEN = "Cannot listen on port"  # Nicotine+'s words (its sandbox is English)
# Installed where qBittorrent has a tunnel of its own (config/app/qBittorrent/netns.sh)
OWN_TUNNEL = Path("/usr/local/bin/x86-64-setup-qbittorrent-netns")
TUNNEL_TRIES = 3  # Unanswered requests before the tunnel's service starts again, in its newest namespace


def forwarded_port(gateway: tuple[str, int] = GATEWAY) -> int | None:
    """What the VPN forwards, None without. The request is the VPN app's own."""
    request = struct.pack("!BBHHHI", 0, 2, 0, 0, 0, 60)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(2)
        try:
            sock.connect(gateway)
            sock.send(request)
            answer = sock.recv(16)
        except OSError:
            return None
    if len(answer) != 16:
        return None
    _, operation, result, _, _, port, _ = struct.unpack("!BBHIHHI", answer)
    return port if operation == 130 and result == 0 and port else None


def processes(name: str) -> list[Path]:
    """/proc folders of the program, or of the script its interpreter runs."""
    found = []
    for process in Path("/proc").glob("[0-9]*"):
        try:
            arguments = (process / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        names = [os.path.basename(argument).decode(errors="replace") for argument in arguments[:2]]
        if names and (names[0] == name or (names[0].startswith("python") and name in names[1:])):
            found.append(process)
    return found


def is_running(name: str) -> bool:
    return bool(processes(name))


def is_listening(process: Path) -> bool:
    try:
        sockets = set()
        for fd in (process / "fd").iterdir():
            try:
                sockets.add(os.readlink(fd))
            except FileNotFoundError:  # Closed meanwhile
                pass
        for table in ("tcp", "tcp6"):
            for line in (process / "net" / table).read_text().splitlines()[1:]:
                fields = line.split()
                if fields[3] == "0A" and f"socket:[{fields[9]}]" in sockets:
                    return True
    except OSError:
        return True  # Cannot tell: leave the port to it
    return False


def nicotine_has_it() -> bool:
    """Nicotine+ runs, and is connected or about to be."""
    running = processes("nicotine")
    if not running:
        return False
    try:
        if time.time() - WANTED.stat().st_mtime < WANTED_FOR:
            return True
    except OSError:
        pass
    return any(is_listening(process) for process in running)


def set_key(text: str, section: str, key: str, value: str) -> str:
    """``text`` (ini) with ``key`` in ``section`` set; everything else kept."""
    line, out, inside, done = f"{key}={value}", [], False, False
    for old in text.splitlines():
        header = re.match(r"^\[(.*)\]\s*$", old)
        if header:
            if inside and not done:
                out.append(line)
                done = True
            inside = header[1] == section
        elif inside and re.match(re.escape(key) + r"\s*=", old):
            if not done:
                out.append(line)
                done = True
            continue
        out.append(old)
    if not done:
        out += ([] if inside else [f"[{section}]"]) + [line]
    return "\n".join(out) + "\n"


def drop_key(text: str, section: str, key: str) -> str:
    """``text`` (ini) without ``key`` in ``section``; everything else kept."""
    out, inside = [], False
    for old in text.splitlines():
        header = re.match(r"^\[(.*)\]\s*$", old)
        if header:
            inside = header[1] == section
        elif inside and re.match(re.escape(key) + r"\s*=", old):
            continue
        out.append(old)
    return "\n".join(out) + "\n"


def write(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(text)
    temporary.replace(path)


def password_hash(password: str, salt: bytes) -> str:
    """qBittorrent's format of a web interface password."""
    digest = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 100000, 64)
    return f'"@ByteArray({base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()})"'


def release() -> None:
    """The port is Nicotine+'s: qBittorrent lets go of it, if it has it."""
    WANTED.touch()
    if not OWN_TUNNEL.exists():  # Otherwise it has its own
        set_qbittorrent_port(DEFAULT_PORT)


def watch(lines) -> None:
    for line in lines:
        print(line, end="", flush=True)
        if CANNOT_LISTEN in line:
            release()


def prepare_nicotine(config: Path, at_login: bool = False) -> None:
    if is_running("nicotine"):
        return  # Only its window is asked for
    text = config.read_text()
    # Disconnected at login only: a start by hand connects, if it did before.
    connects = config.parent / "connects-when-started-by-hand"
    if at_login:
        if not re.search(r"^auto_connect_startup\s*=\s*False", text, re.MULTILINE):
            connects.touch()
        text = set_key(text, "server", "auto_connect_startup", "False")
    elif connects.exists():
        connects.unlink()
        text = set_key(text, "server", "auto_connect_startup", "True")
    # Its port is the VPN's: no UPnP router there, only a warning at each connection.
    text = set_key(text, "server", "upnp", "False")
    port = forwarded_port()
    if port is not None:
        if not at_login:
            release()
        text = set_key(text, "server", "portrange", f"({port}, {port})")
        STARTED.write_text(str(port))
    write(config, text)


def prepare_qbittorrent(conf: Path) -> None:
    if not conf.exists() or is_running("qbittorrent"):
        return
    # Where it has a tunnel of its own, this runs in it (its launcher).
    port = forwarded_port() if OWN_TUNNEL.exists() else None if nicotine_has_it() else forwarded_port()
    password = secrets.token_urlsafe(32)
    text = set_key(conf.read_text(), "BitTorrent", "Session\\Port", str(port or DEFAULT_PORT))
    for key, value in {
        "Enabled": "true", "Address": "127.0.0.1", "Port": WEBUI.rsplit(":", 1)[1],
        "LocalHostAuth": "true", "UseUPnP": "false", "Username": "admin",
        "Password_PBKDF2": password_hash(password, secrets.token_bytes(16)),
    }.items():
        # qBittorrent 5.3 reads [WebUI]; a [Preferences] WebUI\ key is an older
        # one, which its settings migration would copy over the new ones.
        text = drop_key(text, "Preferences", f"WebUI\\{key}")
        text = set_key(text, "WebUI", key, value)
    write(conf, text)
    conf.chmod(0o600)
    PASSWORD_FILE.unlink(missing_ok=True)
    with open(os.open(PASSWORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(password)


class WebInterface:
    """qBittorrent's, logged in once and kept: qBittorrent keeps only its newest logins (15), so one at each
    check (every 10 s) would push the other programs' out within minutes. Logged in again when qBittorrent
    started again (a new password) or forgot this login (403)."""

    def __init__(self) -> None:
        self.opener: urllib.request.OpenerDirector | None = None
        self.password: str | None = None  # The one logged in with
        # Refused: not tried again for an hour (repeated refused logins get 127.0.0.1 banned for that long)
        self.refused: tuple[str, float] | None = None

    def _request(self, path: str, **fields: str) -> str:
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{WEBUI}/api/v2/{path}", data, {"Referer": WEBUI})
        with self.opener.open(request, timeout=5) as response:
            return response.read().decode()

    def _login(self, password: str) -> None:
        if self.refused and self.refused[0] == password and time.monotonic() < self.refused[1] + REFUSED_WAIT:
            raise urllib.error.URLError("qBittorrent refused this password")
        cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
        self.password = None
        try:
            self._request("auth/login", username="admin", password=password)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                self.refused = password, time.monotonic()
            raise
        if not any(c.name.startswith("QBT_SID") or c.name == "SID" for c in cookies):  # "Fails."
            self.refused = password, time.monotonic()
            raise urllib.error.URLError("qBittorrent refused the login")
        self.password = password

    def call(self, path: str, **fields: str) -> str:
        password = PASSWORD_FILE.read_text()
        if password != self.password:
            self._login(password)
        try:
            return self._request(path, **fields)
        except urllib.error.HTTPError as error:
            if error.code != 403:
                raise
            self._login(password)
            return self._request(path, **fields)


QBITTORRENT = WebInterface()


def set_qbittorrent_port(port: int, web: WebInterface = QBITTORRENT) -> bool:
    """False when qBittorrent does not answer."""
    try:
        if json.loads(web.call("app/preferences"))["listen_port"] != port:
            web.call("app/setPreferences", json=json.dumps({"listen_port": port}))
            print(f"qBittorrent listens on {port}", flush=True)
        return True
    except (OSError, urllib.error.URLError, ValueError, KeyError):
        return False


def run() -> None:
    told = None
    while True:
        port = forwarded_port()
        if port and told != port and is_running("nicotine"):
            try:
                started_with = int(STARTED.read_text())
            except (OSError, ValueError):
                started_with = port
            if port != started_with:
                told = port
                subprocess.run(["notify-send", "Nicotine+", f"Proton VPN forwards another port now ({port}): restart Nicotine+ to use it."])
        if port and not OWN_TUNNEL.exists() and not nicotine_has_it():
            set_qbittorrent_port(port)
        time.sleep(INTERVAL)


def run_in_tunnel() -> None:
    """qBittorrent's own tunnel's port, asked from inside it: also renews it (NAT-PMP's 60 s lease). Ends
    when the tunnel stops answering: it may have started again, in another namespace."""
    unanswered = 0
    while unanswered < TUNNEL_TRIES:
        port = forwarded_port()
        unanswered = 0 if port else unanswered + 1
        if port:
            set_qbittorrent_port(port)
        time.sleep(INTERVAL)
    sys.exit("qBittorrent's tunnel does not answer")


if __name__ == "__main__":
    command, *rest = sys.argv[1:] or ["run"]
    if command == "nicotine":
        prepare_nicotine(Path(rest[0]), "--at-login" in rest)
    elif command == "watch":
        watch(sys.stdin)
    elif command == "qbittorrent":
        prepare_qbittorrent(Path(rest[0]))
    elif command == "tunnel":
        run_in_tunnel()
    else:
        run()

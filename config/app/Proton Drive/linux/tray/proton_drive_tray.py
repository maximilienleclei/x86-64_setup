#!/usr/bin/env python3
"""
Proton Drive Top-Bar / System Tray Status Indicator for Linux.
Supports AyatanaAppIndicator3 and AppIndicator3 across GNOME, KDE, XFCE, Cinnamon, MATE.
"""
import datetime
import fcntl
import http.client
import json
import os
import signal
import socket
import stat
import sys
import threading
import time
import urllib.parse
import urllib.request

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except (ValueError, ImportError):
    try:
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3 as AppIndicator
    except (ValueError, ImportError):
        sys.exit(0)

DAEMON_URL = os.environ.get("PROTON_DRIVE_DAEMON_URL", "http://127.0.0.1:49152")
# While syncing, the badge's arrow turns: protondrive-tray-syncing-<n>.png, made by scripts/tray_syncing_frames.py
SYNCING_ICON = "protondrive-tray-syncing"
SYNCING_FRAMES = 45
SYNCING_FRAME_MS = 33  # 30 a second: a turn in 1.5 s
# While it only looks for changes (a full walk, which can take an hour) and no file moves: a still icon, made by
# scripts/tray_checking_icon.py
CHECKING_ICON = "protondrive-tray-checking"

# #98: the drive itself is what people open most
OPEN_DRIVE_LABEL = "Open Proton Drive"
VIEW_ONLINE_LABEL = "View Online"
ONLINE_URL = "https://drive.proton.me"
# What of the drive is on this computer: the Choose files window (linux/chooser/choose_files.py)
CHOOSE_FILES_LABEL = "Choose files…"
INSTALLED_CHOOSER = "/usr/share/proton_drive/choose_files.py"

# #205: what Pause Sync offers, and the request each sends (pause_body)
PAUSE_CHOICES = (("For 1 hour", "hour"), ("Until tomorrow", "tomorrow"), ("Until I resume", "resume"))
RESUME_LABEL = "Resume Sync"
SIGN_IN_LABEL = "Sign in…"

# The answers to the engine's hold of missing files (POST /sync/files-missing)
FILES_DELETE_LABEL = "Delete them from Proton Drive too…"
FILES_KEEP_LABEL = "Keep them in Proton Drive (online only)"
DELETE_BUTTON_LABEL = "Delete from Proton Drive"
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _ms(moment: datetime.datetime) -> int:
    return int(moment.timestamp() * 1000)


def tomorrow_at_eight(now: datetime.datetime) -> int:
    """Tomorrow at 08:00 local time (now is local), in epoch ms."""
    day = now.date() + datetime.timedelta(days=1)
    return _ms(datetime.datetime(day.year, day.month, day.day, 8, 0))


def pause_body(choice: str, now: datetime.datetime) -> dict:
    """The POST /api/pause body for a choice: an hour from now, tomorrow at 08:00, or until resumed (no time)."""
    if choice == "hour":
        return {"paused": True, "until": _ms(now) + 3_600_000}
    if choice == "tomorrow":
        return {"paused": True, "until": tomorrow_at_eight(now)}
    return {"paused": True}


def paused_line(until_ms, now: datetime.datetime) -> str:
    """How long a pause lasts, as upstream's app Home said it (its native-gui/src/home.rs paused_headline): Paused until 15:00
    (today), Paused until tomorrow 08:00, Paused until Mon 08:00 (a later day); Paused with no time."""
    if not isinstance(until_ms, (int, float)) or isinstance(until_ms, bool) or until_ms <= 0:
        return "Paused"
    try:
        until = datetime.datetime.fromtimestamp(until_ms / 1000)
    except (OverflowError, OSError, ValueError):
        return "Paused"  # a time no clock can show: only a corrupt stored value gets here
    clock = until.strftime("%H:%M")
    days = (until.date() - now.date()).days
    if days <= 0:
        return f"Paused until {clock}"
    if days == 1:
        return f"Paused until tomorrow {clock}"
    return f"Paused until {_WEEKDAYS[until.weekday()]} {clock}"


def chooser_candidates():
    """Where the Choose files window may be: installed, else in the source tree next to this file's folder."""
    here = os.path.dirname(os.path.abspath(__file__))
    return [INSTALLED_CHOOSER, os.path.abspath(os.path.join(here, "..", "chooser", "choose_files.py"))]


CONTROL_CONNECT_TIMEOUT = 2.0
# The status may take a few seconds while a big sync keeps the daemon busy (2.4 s on an older laptop's first sync), and
# one answer missed is not the daemon gone: "Can't reach" is shown only after several in a row are missed (the stream
# lost or refused, a request unanswered)
STATUS_TIMEOUT = 5.0
UNREACHABLE_AFTER = 3
# The status as it changes, from the daemon's GET /api/status/stream (nothing is asked on a timer); while the daemon
# can't be reached, it is tried again after a wait that doubles up to the last
STREAM_RETRY_SECONDS = (1, 2, 4, 8, 15, 30)
# The longest a request waits for its reply (the name is shared with the Files extension, whose client matches this one)
MOUNT_READ_TIMEOUT = 15.0


class ControlError(Exception):
    """A control socket request that failed; the message is for the user."""


# Upstream's socket folder name (protondrive), kept on purpose: the daemon listens there (src/daemon/controlServer.ts).
def control_socket_path(env=None, uid=None) -> str:
    """The daemon's control socket, by the rule of its defaultControlSocketPath(): $XDG_RUNTIME_DIR/protondrive/
    control.sock, else <tmpdir>/protondrive-<uid>/control.sock with tmpdir as Node's os.tmpdir() finds it."""
    env = os.environ if env is None else env
    runtime_dir = env.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return os.path.join(runtime_dir, "protondrive", "control.sock")
    tmp = env.get("TMPDIR") or env.get("TMP") or env.get("TEMP") or "/tmp"
    if len(tmp) > 1 and tmp.endswith("/"):
        tmp = tmp[:-1]
    uid = os.getuid() if uid is None else uid
    return os.path.join(tmp, f"protondrive-{uid}", "control.sock")


def build_request(method: str, path: str, body=None) -> bytes:
    """One HTTP/1.1 request that closes the connection after the reply, with a JSON body if given."""
    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    head = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n"
    if body is not None:
        head += f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
    return (head + "\r\n").encode("ascii") + payload


def parse_response(raw: bytes) -> dict:
    """The JSON object of a 2xx reply; anything else raises ControlError with the daemon's error message."""
    malformed = "Malformed reply from the Proton Drive background service"
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise ControlError(malformed)
    lines = head.decode("latin-1").split("\r\n")
    try:
        status = int(lines[0].split()[1])
    except (IndexError, ValueError):
        raise ControlError(malformed) from None
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "content-length" and value.strip().isdigit() and int(value) <= len(body):
            body = body[: int(value)]
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        data = None
    if 200 <= status < 300:
        if not isinstance(data, dict):
            raise ControlError("Unreadable reply from the Proton Drive background service")
        return data
    message = data.get("error") if isinstance(data, dict) else None
    if isinstance(message, str) and message:
        raise ControlError(message)
    raise ControlError(f"The Proton Drive background service answered {status}")


def socket_dir_problem(socket_path: str, uid=None):
    """Why the folder holding the control socket can't be trusted, or None. The daemon makes it a 0700 folder of the
    user's; in the /tmp fallback anyone could make it first. One that is missing just means no daemon runs."""
    directory = os.path.dirname(socket_path) or "/"
    try:
        st = os.lstat(directory)
    except FileNotFoundError:
        return None
    except OSError as err:
        return f"Can't check the Proton Drive control socket's folder {directory} ({err})"
    uid = os.getuid() if uid is None else uid
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or st.st_mode & 0o077:
        return (
            f"The Proton Drive control socket's folder {directory} isn't private to you "
            f"(owner {st.st_uid}, mode {st.st_mode & 0o7777:o}); not connecting to it"
        )
    return None


def connect_control_socket(path=None) -> socket.socket:
    path = control_socket_path() if path is None else path
    problem = socket_dir_problem(path)
    if problem:
        raise ControlError(problem)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(CONTROL_CONNECT_TIMEOUT)
    try:
        sock.connect(path)
    except OSError:
        sock.close()
        raise
    return sock


def control_request(method: str, path: str, body=None, timeout=MOUNT_READ_TIMEOUT, connect=connect_control_socket) -> dict:
    """One request to the daemon's user-only control socket, where the writes live (the TCP API refuses them)."""
    unreachable = "Can't reach the Proton Drive background service"
    try:
        sock = connect()
    except OSError as err:
        raise ControlError(f"{unreachable} ({err})") from err
    try:
        sock.settimeout(timeout)
        sock.sendall(build_request(method, path, body))
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    except socket.timeout as err:
        raise ControlError("Proton Drive is still working on it in the background") from err
    except OSError as err:
        raise ControlError(f"{unreachable} ({err})") from err
    finally:
        sock.close()
    return parse_response(b"".join(chunks))


# A GTK menu grows with its longest label: a file name longer than this is shortened in the middle
NAME_LIMIT = 40


def _short(name: str) -> str:
    if len(name) <= NAME_LIMIT:
        return name
    keep = NAME_LIMIT - 1
    return name[: keep - keep // 2] + "…" + name[-(keep // 2):]


def signed_out(status: dict) -> bool:
    return not status.get("loggedIn", False) or status.get("state") == "unauthenticated"


def _transfers_line(transfers) -> str:
    """What moves, as the app's Home says it."""
    uploads = sum(1 for t in transfers if t.get("direction") == "upload")
    downloads = sum(1 for t in transfers if t.get("direction") == "download")
    if uploads == 0 and downloads == 0:
        return "Checking for changes…"
    if uploads and downloads:
        return f"Syncing {uploads + downloads} files"
    count, verb = (uploads, "Uploading") if uploads else (downloads, "Downloading")
    if count == 1:
        name = next(t for t in transfers if t.get("direction") in ("upload", "download")).get("relPath") or ""
        name = name.rstrip("/").rsplit("/", 1)[-1]
        return f"{verb} {_short(name)}" if name else f"{verb} 1 file"
    return f"{verb} {count} files"


def problem_count(status: dict) -> int:
    """How many things need the user, counted as the app's Needs attention lists them: another account's records,
    files missing, a stopped move of the folder, each unresolved conflict, each file held as cut short
    (one problem for all of them above three, as the app's summary row is), failed files (one line), and the last error
    when neither another account nor missing files explains it."""
    count = 0
    if status.get("accountMismatch"):
        count += 1
    if status.get("filesMissing"):
        count += 1
    vfs = status.get("vfs")
    if isinstance(vfs, dict):
        reason = vfs.get("reason")
        move = vfs.get("move")
        move_to_act_on = isinstance(move, dict) and (move.get("actions") or str(move.get("error") or "").strip())
        if move_to_act_on or reason == "move-failed":
            count += 1
    stats = status.get("stats") or {}
    count += int(stats.get("unresolvedConflicts") or 0)
    held = int(stats.get("cutShortFiles") or 0)
    count += held if held <= 3 else 1
    if int(stats.get("errorItems") or 0) > 0:
        count += 1
    if not status.get("filesMissing") and not status.get("accountMismatch") and str(status.get("lastError") or "").strip():
        count += 1
    return count


def problem_lines(status: dict) -> list:
    """What problem_count counts, in words: one line for each kind of problem, saying what it is and what to do."""
    lines = []
    mismatch = status.get("accountMismatch")
    if mismatch:
        message = mismatch.get("message") if isinstance(mismatch, dict) else str(mismatch)
        lines.append(message or "This folder's records are of another Proton account: sign in with that account.")
    if status.get("filesMissing"):
        lines.append("Files are missing from the Proton Drive folder: choose in the menu whether they were deleted on "
                     "purpose or are to be kept online only.")
    vfs = status.get("vfs")
    if isinstance(vfs, dict):
        reason = vfs.get("reason")
        move = vfs.get("move")
        move_error = str(move.get("error") or "").strip() if isinstance(move, dict) else ""
        if (isinstance(move, dict) and (move.get("actions") or move_error)) or reason == "move-failed":
            lines.append("Moving the Proton Drive folder stopped"
                         + (f": {move_error}" if move_error else "") + ". Restart Proton Drive to finish moving it.")
    stats = status.get("stats") or {}
    conflicts = int(stats.get("unresolvedConflicts") or 0)
    if conflicts:
        lines.append(f"{conflicts} files changed here and in Proton Drive at once: choose which to keep with "
                     "`proton_drive conflicts` in a terminal.")
    held = int(stats.get("cutShortFiles") or 0)
    if held:
        lines.append(f"{held} files couldn't be downloaded completely: the disk was full. Free some space; they "
                     "download again by themselves.")
    errors = int(stats.get("errorItems") or 0)
    if errors > 0:
        lines.append(f"{errors} files couldn't be synced. They are tried again by themselves; Try again now does it at once.")
    error = str(status.get("lastError") or "").strip()
    if not status.get("filesMissing") and not status.get("accountMismatch") and error:
        lines.append(error)
    return lines


def can_try_again(status: dict) -> bool:
    """Whether a sync pass now could solve something the problems window shows: a sync error or files that failed."""
    stats = status.get("stats") or {}
    return int(stats.get("errorItems") or 0) > 0 or bool(str(status.get("lastError") or "").strip())


def status_line(status: dict, now=None):
    """The tray's status line and icon, the first that applies of: signed out, paused, moving files, what moves,
    problems, sync stopped, waiting for disk space (downloads that wait for room, see the engine's roomToDownload), up
    to date. In upstream's app words (its native-gui/src/home.rs status_summary). Never the
    engine's own action text."""
    if signed_out(status):
        return "Signed out", "protondrive-tray-error"
    settings = status.get("settings") or {}
    if status.get("state") == "paused" or settings.get("paused"):
        return paused_line(settings.get("pausedUntil"), now or datetime.datetime.now()), "protondrive-tray-paused"
    vfs = status.get("vfs")
    if isinstance(vfs, dict) and vfs.get("reason") == "moving":
        return "Moving files…", "protondrive-tray-syncing"
    if status.get("state") == "syncing":
        transfers = status.get("activeTransfers") or []
        waiting = int(status.get("pendingUploads") or 0)
        if transfers:
            return _transfers_line(transfers), SYNCING_ICON
        if waiting:
            return f"{waiting} file{'' if waiting == 1 else 's'} waiting to upload", SYNCING_ICON
        return _transfers_line([]), CHECKING_ICON
    if problem_count(status):
        # The count is on the clickable item just below (problems_label), so this line doesn't repeat it
        return "Needs attention", "protondrive-tray-error"
    if status.get("state") == "error":
        return "Sync stopped", "protondrive-tray-error"
    if (status.get("waitingForRoom") or {}).get("items"):
        return "Waiting for disk space", "protondrive-tray-error"
    return "Up to date", "protondrive-tray-idle"


def files_missing_confirmation(missing: dict):
    """The title, message and destructive button of the dialog before the missing files are deleted in Proton Drive."""
    names = [str(n) for n in missing.get("names") or []]
    shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    items = int(missing.get("items") or 0)
    message = (
        f"{items} items ({shown}) are missing from {missing.get('root') or 'the Proton Drive folder'}. "
        "If you deleted them on purpose, they go to the Proton Drive trash too, on every device. "
        "If they are only on a disk that isn't there, keep them instead."
    )
    return "Delete the missing files from Proton Drive?", message, DELETE_BUTTON_LABEL


def confirm_destructive(title: str, message: str, button: str) -> bool:
    """A modal dialog asking before something is deleted in Proton Drive: Cancel is the default, the delete button is
    marked destructive. True only when the user chose the delete."""
    dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE, text=title)
    dialog.format_secondary_text(message)
    dialog.set_title("Proton Drive")
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    delete = dialog.add_button(button, Gtk.ResponseType.ACCEPT)
    delete.get_style_context().add_class("destructive-action")
    dialog.set_default_response(Gtk.ResponseType.CANCEL)
    try:
        return dialog.run() == Gtk.ResponseType.ACCEPT
    finally:
        dialog.destroy()


def problems_label(count: int) -> str:
    """The menu item that shows what needs the user (on_problems), while something does."""
    return "⚠ 1 problem needs you" if count == 1 else f"⚠ {count} problems need you"


def _one_decimal(b: int) -> str:
    """Bytes with one decimal, in 1024s, as the app shows storage."""
    val = float(b)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0:
            return f"{int(val)} B" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"


def storage_line(account: dict):
    """'13.6 GB of 510.0 GB used', or None while the account's storage isn't known."""
    used, total = int(account.get("usedSpace") or 0), int(account.get("maxSpace") or 0)
    if total <= 0:
        return None
    return f"{_one_decimal(used)} of {_one_decimal(total)} used"


def notify(title: str, body: str) -> None:
    """A desktop notification; nothing happens if notify-send is missing.

    "--" ends notify-send's options, so a title or body that starts with "-" is text. The body is markup, so its & < >
    are escaped; the title is plain text, shown as it is.
    """
    body = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    try:
        spawn_detached(["notify-send", "--app-name=Proton Drive", "--icon=net.leclei.ProtonDrive", "--", title, body])
    except OSError:
        pass


def spawn_detached(argv) -> None:
    """Launch argv like Popen(start_new_session=True): own session, stdio on /dev/null,
    no inherited fds and default SIGPIPE/SIGXFSZ handling.

    A GLib child watch reaps it when it exits, so it never lingers as a zombie of this
    long-running tray. Raises OSError if argv[0] can't be executed.
    """
    file_actions = [(os.POSIX_SPAWN_OPEN, fd, os.devnull, os.O_RDWR, 0) for fd in (0, 1, 2)]
    if hasattr(os, "POSIX_SPAWN_CLOSEFROM"):  # Python 3.13+
        file_actions.append((os.POSIX_SPAWN_CLOSEFROM, 3))
    pid = os.posix_spawnp(
        argv[0],
        argv,
        os.environ,
        file_actions=file_actions,
        setsid=True,
        setsigdef=(signal.SIGPIPE, signal.SIGXFSZ),
    )
    GLib.child_watch_add(GLib.PRIORITY_DEFAULT, pid, lambda *_: None)


def find_icon_dir() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.abspath(os.path.join(here, "../../assets/app-icon/tray")),
        os.path.expanduser("~/.local/share/proton_drive/tray"),
        "/usr/share/proton_drive/tray",
        os.path.expanduser("~/.local/share/icons/hicolor/64x64/apps"),
        "/usr/share/icons/hicolor/64x64/apps",
    ]
    for path in candidates:
        if os.path.isfile(os.path.join(path, "protondrive-tray-idle.png")):
            return path
    return candidates[0]


def open_status_stream():
    """The daemon's status stream: its lines, as they come (one whole status each). Connecting may take STATUS_TIMEOUT;
    then it waits for the next line however long (the daemon sends one only when the status changes)."""
    url = urllib.parse.urlsplit(DAEMON_URL)
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=STATUS_TIMEOUT)
    try:
        conn.request("GET", "/api/status/stream")
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"the status stream answered {resp.status}")
        conn.sock.settimeout(None)
        while True:
            line = resp.readline()
            if not line:
                return
            yield line.decode("utf-8")
    finally:
        conn.close()


def follow_status(on_status, on_missed, stop=lambda: False, connect=open_status_stream, sleep=time.sleep):
    """Each status the daemon sends to on_status; its stream lost or refused to on_missed (as a missed answer), then
    tried again after a wait (STREAM_RETRY_SECONDS) that starts over once connected."""
    attempt = 0
    while not stop():
        try:
            for line in connect():
                attempt = 0
                if line.strip():
                    on_status(json.loads(line))
        except (OSError, ValueError, http.client.HTTPException):
            pass
        on_missed()
        sleep(STREAM_RETRY_SECONDS[min(attempt, len(STREAM_RETRY_SECONDS) - 1)])
        attempt += 1


class ProtonDriveTrayIndicator:
    def __init__(self):
        icon_dir = find_icon_dir()
        # The indicator id derives from upstream's app ID, kept on purpose: the desktop remembers the tray icon by it.
        self.indicator = AppIndicator.Indicator.new(
            "net.leclei.ProtonDrive.tray",
            "protondrive-tray-idle",
            AppIndicator.IndicatorCategory.APPLICATION_STATUS,
        )
        if os.path.isdir(icon_dir):
            self.indicator.set_icon_theme_path(icon_dir)
        self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.indicator.set_title("Proton Drive")

        self.paused = False
        self.sync_dir = os.path.expanduser("~/ProtonDrive")

        self.menu = Gtk.Menu()

        # What is going on, greyed: the same status line as the app's Home, and the storage
        self.status_item = Gtk.MenuItem(label="Starting…")
        self.status_item.set_sensitive(False)
        self.menu.append(self.status_item)

        # Only while signed out (a fresh machine, say): opens Proton's sign-in page in the browser
        self.sign_in_item = Gtk.MenuItem(label=SIGN_IN_LABEL)
        self.sign_in_item.connect("activate", self.on_sign_in)
        self.sign_in_item.set_no_show_all(True)
        self.menu.append(self.sign_in_item)

        self.storage_item = Gtk.MenuItem(label="")
        self.storage_item.set_sensitive(False)
        self.storage_item.set_no_show_all(True)
        self.menu.append(self.storage_item)

        # Only while something needs the user: opens the sync folder
        self.problems_item = Gtk.MenuItem(label="")
        self.problems_item.connect("activate", self.on_problems)
        self.problems_item.set_no_show_all(True)
        self.menu.append(self.problems_item)

        # What the engine holds for the user to answer, shown only while it holds (see poll_status): what was last
        # shown, which an answer names, so a hold that changed meanwhile is refused rather than acted on
        self.files_missing = None
        self.files_delete_item = self._hold_item(FILES_DELETE_LABEL, self.on_files_missing_delete)
        self.files_keep_item = self._hold_item(FILES_KEEP_LABEL, self.on_files_missing_keep)

        self.menu.append(Gtk.SeparatorMenuItem())

        open_drive_item = Gtk.MenuItem(label=OPEN_DRIVE_LABEL)
        open_drive_item.connect("activate", self.on_open_drive)
        self.menu.append(open_drive_item)

        view_online_item = Gtk.MenuItem(label=VIEW_ONLINE_LABEL)
        view_online_item.connect("activate", self.on_view_online)
        self.menu.append(view_online_item)

        self.choose_files_item = Gtk.MenuItem(label=CHOOSE_FILES_LABEL)
        self.choose_files_item.connect("activate", self.on_choose_files)
        self.menu.append(self.choose_files_item)

        self.menu.append(Gtk.SeparatorMenuItem())

        sync_now_item = Gtk.MenuItem(label="Sync Now")
        sync_now_item.connect("activate", self.on_sync_now)
        self.menu.append(sync_now_item)

        # #205: while not paused, Pause Sync opens its choices; while paused, Resume Sync shows in its place
        self.pause_item = Gtk.MenuItem(label="Pause Sync")
        pause_menu = Gtk.Menu()
        for label, choice in PAUSE_CHOICES:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", self.on_pause_choice, choice)
            pause_menu.append(item)
        self.pause_item.set_submenu(pause_menu)
        self.menu.append(self.pause_item)

        self.resume_item = Gtk.MenuItem(label=RESUME_LABEL)
        self.resume_item.connect("activate", self.on_resume)
        self.resume_item.set_no_show_all(True)
        self.menu.append(self.resume_item)

        self.menu.append(Gtk.SeparatorMenuItem())

        quit_item = Gtk.MenuItem(label="Quit Proton Drive")
        quit_item.connect("activate", self.on_quit)
        self.menu.append(quit_item)

        self.menu.show_all()
        self.indicator.set_menu(self.menu)

        self.poll_status()
        # The status as the daemon sends it, shown from GTK's loop
        threading.Thread(
            target=follow_status,
            args=(lambda data: GLib.idle_add(self.show_status, data), lambda: GLib.idle_add(self.status_missed)),
            name="status-stream", daemon=True,
        ).start()

    def _hold_item(self, label, handler):
        item = Gtk.MenuItem(label=label)
        if handler is not None:
            item.connect("activate", handler)
        item.set_no_show_all(True)
        self.menu.append(item)
        return item

    def _show_holds(self, files_missing):
        self.files_missing = files_missing if isinstance(files_missing, dict) else None
        for item in (self.files_delete_item, self.files_keep_item):
            item.set_visible(self.files_missing is not None)

    def poll_status(self) -> bool:
        """The status asked once (at the start, and after an answer the tray sent); the stream sends the rest."""
        try:
            req = urllib.request.Request(f"{DAEMON_URL}/api/status", method="GET")
            with urllib.request.urlopen(req, timeout=STATUS_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            self.status_missed()
            return False
        self.show_status(data)
        return False

    def show_status(self, data) -> bool:
        """What a status says, in the menu and the icon (False: once, for GLib.idle_add)."""
        try:
            self.missed_polls = 0

            settings = data.get("settings") or {}
            self.paused = bool(settings.get("paused", False)) or data.get("state") == "paused"
            self.sync_dir = data.get("syncDir") or os.path.expanduser("~/ProtonDrive")

            text, icon = status_line(data)
            self.status_item.set_label(text)
            self._show_icon(icon, text)

            storage = storage_line(data.get("account") or {})
            self.storage_item.set_label(storage or "")
            self.storage_item.set_visible(storage is not None)

            self.sign_in_item.set_visible(signed_out(data))

            problems = 0 if signed_out(data) else problem_count(data)
            self.problems_item.set_label(problems_label(problems))
            self.problems_item.set_visible(problems > 0)
            if signed_out(data):
                self._show_holds(None)
            else:
                self._show_holds(data.get("filesMissing"))

            self.pause_item.set_visible(not self.paused)
            self.resume_item.set_visible(self.paused)
        except Exception:
            self.status_missed()
        return False

    def status_missed(self) -> bool:
        """No status this time; "Can't reach" once several in a row are missed (False: once, for GLib.idle_add)."""
        self.missed_polls = getattr(self, "missed_polls", 0) + 1
        if self.missed_polls < UNREACHABLE_AFTER:
            return False  # What it showed stays until several in a row are missed
        offline = "Can't reach Proton Drive's background service"
        self._show_icon("protondrive-tray-error", offline)
        self.status_item.set_label(offline)
        self.storage_item.set_visible(False)
        self.problems_item.set_visible(False)
        self.sign_in_item.set_visible(False)  # Signing in needs the service, which can't be reached
        self._show_holds(None)
        return False

    def _show_icon(self, icon, text):
        """The icon, turning while it is the syncing one (until another is shown)."""
        self.icon_text = text
        if icon == SYNCING_ICON:
            if getattr(self, "syncing_timer", None) is None:
                self.syncing_frame = 0
                self.syncing_timer = GLib.timeout_add(SYNCING_FRAME_MS, self._next_syncing_frame)
            self.indicator.set_icon_full(f"{SYNCING_ICON}-{self.syncing_frame}", text)
            return
        if getattr(self, "syncing_timer", None) is not None:
            GLib.source_remove(self.syncing_timer)
            self.syncing_timer = None
        self.indicator.set_icon_full(icon, text)

    def _next_syncing_frame(self) -> bool:
        self.syncing_frame = (self.syncing_frame + 1) % SYNCING_FRAMES
        self.indicator.set_icon_full(f"{SYNCING_ICON}-{self.syncing_frame}", self.icon_text)
        return True

    def on_sign_in(self, _widget):
        """Signs in as `proton_drive auth login` does: Proton's page in the browser, then the running service is
        told of the new session, and the status stream shows the folder syncing."""
        try:
            spawn_detached(["proton_drive", "auth", "login"])
        except OSError as err:
            notify("Proton Drive couldn't open the sign-in", str(err))

    def on_files_missing_delete(self, _widget):
        """The missing files were deleted on purpose: asked first, then they go to the Proton Drive trash."""
        missing = self.files_missing
        if not missing:
            return
        if not confirm_destructive(*files_missing_confirmation(missing)):
            return
        self._answer("/sync/files-missing",
                     {"action": "delete-in-cloud", "root": missing.get("root"), "names": missing.get("names")})

    def on_files_missing_keep(self, _widget):
        """The missing files stay in Proton Drive, online only: nothing is deleted, so nothing is asked."""
        missing = self.files_missing
        if not missing:
            return
        self._answer("/sync/files-missing",
                     {"action": "keep-online-only", "root": missing.get("root"), "names": missing.get("names")})

    def _answer(self, path, body):
        """Sends an answer over the control socket; the daemon's refusal (what is held changed, say) is shown."""
        try:
            control_request("POST", path, body)
        except ControlError as err:
            notify("Proton Drive couldn't do that", str(err))
        self.poll_status()

    def on_problems(self, _widget):
        """What needs the user, in words, with Try again now when a sync pass could solve it."""
        try:
            status = json.loads(urllib.request.urlopen(f"{DAEMON_URL}/api/status", timeout=5).read())
        except (OSError, ValueError) as err:
            notify("Proton Drive isn't answering", str(err))
            return
        lines = problem_lines(status)
        dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE,
                                   text=problems_label(problem_count(status)).lstrip("⚠ ") if lines else "Nothing needs you now")
        dialog.format_secondary_text("\n\n".join(lines))
        dialog.set_title("Proton Drive")
        if lines and can_try_again(status):
            dialog.add_button("Try again now", Gtk.ResponseType.ACCEPT)
        dialog.add_button("Close", Gtk.ResponseType.CLOSE)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
        try:
            answer = dialog.run()
        finally:
            dialog.destroy()
        if answer == Gtk.ResponseType.ACCEPT:
            self.on_sync_now(None)
        self.poll_status()

    def on_open_drive(self, _widget):
        """The drive itself, in Files (#98)."""
        spawn_detached(["xdg-open", self.sync_dir])

    def on_view_online(self, _widget):
        spawn_detached(["xdg-open", ONLINE_URL])

    def on_choose_files(self, _widget):
        """The Choose files window, installed or from the source tree; it keeps itself to one window."""
        for script in chooser_candidates():
            if os.path.isfile(script):
                try:
                    spawn_detached([script])
                    return
                except OSError as err:
                    notify("Couldn't open Choose files", str(err))
                    return
        notify("Couldn't open Choose files", "The Choose files window isn't installed")

    def on_sync_now(self, _widget):
        try:
            req = urllib.request.Request(f"{DAEMON_URL}/api/sync", method="POST")
            urllib.request.urlopen(req, timeout=1.5)
        except Exception:
            pass
        self.poll_status()

    def on_pause_choice(self, _widget, choice):
        self._post_pause(pause_body(choice, datetime.datetime.now()))

    def on_resume(self, _widget):
        self._post_pause({"paused": False})

    def _post_pause(self, body):
        try:
            payload = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                f"{DAEMON_URL}/api/pause",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=1.5)
        except Exception:
            pass
        self.poll_status()

    def on_quit(self, _widget):
        try:
            req = urllib.request.Request(f"{DAEMON_URL}/api/quit", method="POST")
            urllib.request.urlopen(req, timeout=1.0)
        except Exception:
            pass
        Gtk.main_quit()


def main():
    # Upstream's lock name, kept on purpose: an older tray still running holds the same lock, so only one ever shows.
    lock_path = f"/tmp/protondrive-tray-{os.getuid()}.lock"
    lock_file = open(lock_path, "a+")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
    except OSError:
        sys.exit(0)

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    ProtonDriveTrayIndicator()
    Gtk.main()


if __name__ == "__main__":
    main()

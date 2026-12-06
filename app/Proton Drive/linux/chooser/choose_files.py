#!/usr/bin/python3
"""Choose files: what of Proton Drive is on this computer, as a tree of the drive with a box per item. Ticked is on
this computer, unticked hidden from it, mixed something hidden (or online only) below it. A folder with all it holds
unticked stays mixed: the folder alone is here, empty ("Only this folder" on its right-click menu does that at once).

Folders are listed as they are opened (GET /remote/children on the daemon's control socket, which only reads). Ticking
and unticking change the tree alone; Apply sends the difference as unhides, hides, pins and keeps (a keep is an unhide
and a pin at once; POST /availability), one after the other, stopping at the first that fails. Cancel sends nothing.
Apply hides the window at once: a keep is answered only once all of it is downloaded, so the rest is sent in the
background, and what went wrong is said in a desktop notification. Choose files can be opened again meanwhile.

What is ticked here is also recorded, at Apply and before anything is sent, in CHOSEN_LIST: this computer's selection, which
x86-64_setup keeps it to (made from the machine's configuration once; Digital Play Interface adds and removes the
games it keeps in it too).

The tick and plan logic (Choice) is a port of upstream's native-gui/src/choose_files.rs (not carried here), for the plain folder layout.
Only the standard library and PyQt6 are used; the logic and the client work without PyQt6.
"""
import fcntl
import json
import os
import socket
import stat
import subprocess
import sys
import threading
from urllib.parse import quote

# What an item's box shows
ON, OFF, MIXED = "on", "off", "mixed"

# An item's state here, as GET /remote/children gives it: hidden by its own hide or one above it; a folder with
# something hidden below it; not hidden but none of it on this computer; a folder partly on this computer; here
HIDDEN, PARTLY, ONLINE, SOME, HERE = "hidden", "partly", "online", "some", "here"
STATES = (HIDDEN, PARTLY, ONLINE, SOME, HERE)

# How far a folder's children are known
NOT_ASKED, LOADING, FAILED, LISTED = "not-asked", "loading", "failed", "listed"

# This computer's selection, one Proton Drive path a line (x86-64_setup's config/proton_drive/proton_drive_ready.py
# keeps the computer to it)
CHOSEN_LIST = os.path.expanduser("~/app/Proton Drive/selection")
GIT_CHECKOUTS_SERVICE = "x86-64-setup-git-checkouts.service"

TITLE = "Choose files — Proton Drive"
# The window's desktop entry (proton_drive-choose-files.desktop, hidden, installed beside it): KDE shows the window with
# its icon and name, and Qt registers the app with the desktop portal by it
DESKTOP_FILE_NAME = "proton_drive-choose-files"


def child_path(parent: str, name: str) -> str:
    """The path of `name` in the folder at `parent` ('' is the top of the drive)."""
    return name if parent == "" else f"{parent}/{name}"


def parent_of(path: str):
    """The folder holding `path`, None for the top."""
    if path == "":
        return None
    i = path.rfind("/")
    return "" if i < 0 else path[:i]


def within(path: str, folder: str) -> bool:
    """Whether `path` is `folder` or below it."""
    return folder == "" or path == folder or path.startswith(folder + "/")


def format_bytes(n: int) -> str:
    """As the app shows a size: bytes, then one decimal in 1024s."""
    if n < 1024:
        return f"{n} B"
    units = ("KB", "MB", "GB", "TB")
    val, idx = n / 1024.0, 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.1f} {units[idx]}"


class RemoteChild:
    """One child of a folder, as GET /remote/children lists it."""

    __slots__ = ("name", "folder", "size", "state")

    def __init__(self, name, folder, size, state):
        self.name, self.folder, self.size, self.state = name, folder, size, state

    def __eq__(self, other):
        return isinstance(other, RemoteChild) and all(getattr(self, a) == getattr(other, a) for a in self.__slots__)

    def __repr__(self):
        return f"RemoteChild({self.name!r}, {self.folder!r}, {self.size!r}, {self.state!r})"


class Item:
    __slots__ = ("name", "folder", "size", "state", "listing", "children", "error")

    def __init__(self, name, folder, size, state):
        self.name, self.folder, self.size, self.state = name, folder, size, state
        self.listing = NOT_ASKED
        self.children = []  # their paths, in the order listed
        self.error = None


class Step:
    """One action Apply sends."""

    __slots__ = ("action", "path")
    _GOING = {"hide": "Hiding", "unhide": "Unhiding", "pin": "Downloading", "keep": "Downloading",
              "unpin": "Leaving new arrivals online only in"}
    _VERB = {"hide": "hide {}", "unhide": "unhide {}", "pin": "keep {} on this computer", "keep": "keep {} on this computer",
             "unpin": "leave what comes into {} online only"}

    def __init__(self, action, path):
        self.action, self.path = action, path

    def going(self, number: int, total: int) -> str:
        return f"{self._GOING[self.action]} {self.path} ({number} of {total})…"

    def failed(self, error: str) -> str:
        return f"Couldn't {self._VERB[self.action].format(self.path)}: {error}"

    def __eq__(self, other):
        return isinstance(other, Step) and (self.action, self.path) == (other.action, other.path)

    def __repr__(self):
        return f"Step({self.action!r}, {self.path!r})"


class Choice:
    """The window's state, without Qt: what is listed, what was ticked or unticked, and what Apply would send."""

    def __init__(self, hidden_list):
        # By path; '' is the top of the drive
        self.items = {"": Item("", True, None, HERE)}
        # The ticks and unticks made in the window, by path: each holds for what is below it, unless changed there
        self.explicit = {}
        # What is hidden by its own hide, as listed when the window opened: what a ticked folder whose contents were
        # never listed has to unhide
        self.hidden_list = list(hidden_list)

    def item(self, path):
        return self.items.get(path)

    def ask(self, path) -> bool:
        """The folder at `path` is to be listed: whether to ask the daemon (not when it was listed or is being)."""
        item = self.items.get(path)
        if item is not None and item.folder and item.listing in (NOT_ASKED, FAILED):
            item.listing = LOADING
            return True
        return False

    def listed(self, path, children, error=None):
        """The daemon's answer for the folder at `path` (children, or else error); one not asked for is left out."""
        item = self.items.get(path)
        if item is None or item.listing != LOADING:
            return
        if error is not None or children is None:
            item.listing, item.error = FAILED, error or "Unknown error"
            return
        paths = []
        for child in children:
            p = child_path(path, child.name)
            self.items[p] = Item(child.name, child.folder, child.size, child.state)
            paths.append(p)
        item.listing, item.children, item.error = LISTED, paths, None

    def tick(self, path):
        """What the box of the item at `path` shows: a folder whose contents are listed shows what they show, anything
        else the nearest tick or untick made at or above it, or else its state."""
        item = self.items.get(path)
        if item is None:
            return OFF
        if item.listing == LISTED and item.children:
            on = off = False
            for child in item.children:
                t = self.tick(child)
                if t == MIXED:
                    return MIXED
                if t == ON:
                    on = True
                else:
                    off = True
            if on and off:
                return MIXED
            if on:
                return ON
            return MIXED if self.present(path) else OFF  # The folder alone
        at = path
        while at is not None:
            if at in self.explicit:
                return ON if self.explicit[at] else OFF
            at = parent_of(at)
        if item.state in (HIDDEN, ONLINE):
            return OFF
        if item.state in (PARTLY, SOME):
            return MIXED
        return ON

    def present(self, path) -> bool:
        """Whether the item at `path` itself is to be on this computer, whatever of what it holds is: the nearest tick
        or untick made at or above it, or else its state."""
        at = path
        while at is not None:
            if at in self.explicit:
                return self.explicit[at]
            at = parent_of(at)
        item = self.items.get(path)
        return item is not None and item.state not in (HIDDEN, ONLINE)

    def alone(self, path) -> bool:
        """The folder at `path` is to be here, empty: listed, all it holds unticked, and itself present."""
        item = self.items.get(path)
        return (item is not None and item.folder and item.listing == LISTED and bool(item.children)
                and all(self.tick(child) == OFF for child in item.children) and self.present(path))

    def touched(self, path) -> bool:
        """A tick or untick was made at, above or below `path`."""
        return any(within(p, path) or within(path, p) for p in self.explicit)

    def only_folder(self, path):
        """The folder at `path` alone, nothing it holds (it has to be listed): it ticked, all it holds unticked."""
        item = self.items.get(path)
        if item is None or not item.folder or item.listing != LISTED:
            return
        self.explicit = {p: v for p, v in self.explicit.items() if not within(p, path)}
        self.explicit[path] = True
        for child in item.children:
            self.explicit[child] = False

    def toggle(self, path):
        """A click on the item's box: a ticked one is unticked, anything else ticked, and so is everything below it."""
        ticked = self.tick(path) != ON
        self.explicit = {p: v for p, v in self.explicit.items() if not within(p, path)}
        self.explicit[path] = ticked

    def steps(self):
        """What Apply sends, in order: the unhides, then the hides, then the pins and keeps (a pin last, as an unhide
        below a pinned folder leaves what it unhid online-only, and a pin marks all of its folder), then the unpins.

        An unticked item is hidden, unless it is hidden by its own hide already, or online only (not here either). A
        ticked or mixed item hidden by its own hide is unhidden; inside it, what is unticked is hidden again, so only
        what was ticked comes (an unhide is only ever of an item's own hide). Online-only is not on this computer, so a
        ticked item not all here is also kept here (a pin, of the topmost such item). An item both unhidden and pinned
        is kept instead, one step: all of it is ticked, so nothing in it is hidden, and the daemon lists it once.

        A folder alone (alone()), when changed here: all it holds is hidden, online only too, and it is pinned if it
        may not be here yet (nothing left in it to download: the pin only makes it here), then unpinned, so what comes
        into it from elsewhere stays online only."""
        unhides, hides, pins, unpins = [], [], [], []
        self._plan("", False, unhides, hides, pins, unpins)
        return unhides + hides + pins + unpins

    def _plan(self, folder, pinned_above, unhides, hides, pins, unpins):
        parent = self.items.get(folder)
        if parent is None or parent.listing != LISTED:
            return
        folder_hidden = parent.state == HIDDEN
        for path in parent.children:
            item = self.items.get(path)
            if item is None:
                continue
            tick = self.tick(path)
            # Hidden by its own hide: the folder holding it isn't hidden
            own_hide = item.state == HIDDEN and not folder_hidden
            if tick == OFF:
                # Online only is already not on this computer, as unticked shows: hiding it is no change, and every one
                # left as it was would otherwise be hidden by Apply
                if not own_hide and item.state != ONLINE:
                    hides.append(Step("hide", path))
                continue
            # Ticked and not all here yet (hidden, online only, or partly here): kept here, by a pin of the topmost one
            pin = tick == ON and item.state in (HIDDEN, ONLINE, SOME) and not pinned_above
            if own_hide and pin:
                pins.append(Step("keep", path))
            elif own_hide:
                unhides.append(Step("unhide", path))
            elif pin:
                pins.append(Step("pin", path))
            if not item.folder:
                continue
            if self.alone(path) and self.touched(path):
                for child in item.children:
                    inside = self.items[child]
                    if not (inside.state == HIDDEN and item.state != HIDDEN):  # Not already hidden by its own hide
                        hides.append(Step("hide", child))
                if item.state in (HIDDEN, ONLINE, PARTLY):
                    pins.append(Step("pin", path))
                unpins.append(Step("unpin", path))
            elif item.listing == LISTED:
                self._plan(path, pinned_above or pin, unhides, hides, pins, unpins)
            elif tick == ON and item.state == PARTLY:
                # Ticked whole without being opened: what is hidden in it, as listed when the window opened, comes back
                for hidden in self.hidden_list:
                    if hidden != path and within(hidden, path):
                        pins.append(Step("keep", hidden))


def read_list(path) -> list:
    """A list of Proton Drive paths, one a line (none if the file isn't there); one ending in "/" (a folder alone)
    stays so."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [line.strip() for line in f]
            return [line.strip("/") + ("/" if line.endswith("/") else "") for line in lines if line.strip("/")]
    except OSError:
        return []


def write_list(path, paths) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    staged = path + ".new"
    with open(staged, "w", encoding="utf-8") as f:
        f.write("".join(f"{p}\n" for p in paths))
    os.replace(staged, path)


def chosen_after(choice, previous) -> list:
    """This computer's selection once Apply sent `choice`: the earlier one (`previous`) with what was ticked added,
    and what was unticked taken out. A selection only says what is included, so unticking something inside a chosen
    folder replaces that folder by what else it holds, as listed here. In a folder never opened here, the earlier
    selection stays as it was. A folder alone (Choice.alone()) is its path and "/"; one that is no longer alone, or
    holds something chosen, loses that line."""
    chosen = list(previous)
    for path, ticked in sorted(choice.explicit.items(), key=lambda entry: entry[0].count("/")):
        if ticked:
            if not any(within(path, p) for p in chosen):
                chosen = [p for p in chosen if not within(p, path)] + [path]
            continue
        around = [p for p in chosen if within(path, p) and p != path]
        chosen = [p for p in chosen if not within(p, path) and p not in around]
        for folder in around:
            chosen += _rest_of(choice, folder, path)
    for path in sorted(choice.items):
        if path and choice.alone(path) and choice.touched(path) and path + "/" not in chosen:
            chosen.append(path + "/")
    return [p for p in chosen if not p.endswith("/") or not any(
        q != p and (q.startswith(p) or within(p[:-1], q)) for q in chosen)]


def _rest_of(choice, folder, out) -> list:
    """What the folder holds besides `out` (inside it), as the paths of what is left at each level down to it."""
    rest, at = [], folder
    while at != out:
        item = choice.items.get(at)
        if item is None or not item.children:
            return rest
        step = next((child for child in item.children if within(out, child)), None)
        rest += [child for child in item.children if child != step]
        if step is None:
            return rest
        at = step
    return rest


def _kept_leaves(kept):
    """The kept things themselves: not the folders holding them, and not the engine's downloads in progress."""
    return [
        p
        for p in kept
        if not any(q.startswith(p + "/") for q in kept) and not p.rsplit("/", 1)[-1].startswith(".proton-drive-tmp-")
    ]


def availability_notice(result):
    """What a POST /availability result has to say, as the app says it, or None."""
    if not isinstance(result, dict):
        return None
    refused = result.get("refused")
    if isinstance(refused, str) and refused:
        return refused
    kept = [p for p in (result.get("kept") or []) if isinstance(p, str)]
    leaves = _kept_leaves(kept)
    if not leaves:
        return None
    n = len(leaves)
    subject, verb, pronoun = ("item", "stays", "it isn't") if n == 1 else ("items", "stay", "they aren't")
    names = ", ".join(leaves[:3]) + (f" and {n - 3} more" if n > 3 else "")
    return f"{n} {subject} {verb} on this computer because {pronoun} safely in Proton Drive: {names}"


# ---- The daemon's control socket ----


class ControlError(Exception):
    """A control socket request that failed; the message is for the user."""


class Unreachable(ControlError):
    """No daemon to talk to."""


# Upstream's socket folder name (protondrive), kept on purpose: the daemon listens there (src/daemon/controlServer.ts).
def control_socket_path(env=None, uid=None) -> str:
    """The daemon's defaultControlSocketPath(): $XDG_RUNTIME_DIR/protondrive/control.sock, else
    <tmpdir>/protondrive-<uid>/control.sock with tmpdir as Node's os.tmpdir() finds it."""
    env = os.environ if env is None else env
    runtime_dir = env.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return os.path.join(runtime_dir, "protondrive", "control.sock")
    tmp = env.get("TMPDIR") or env.get("TMP") or env.get("TEMP") or "/tmp"
    if len(tmp) > 1 and tmp.endswith("/"):
        tmp = tmp[:-1]
    uid = os.getuid() if uid is None else uid
    return os.path.join(tmp, f"protondrive-{uid}", "control.sock")


def socket_dir_problem(socket_path: str, uid=None):
    """Why the folder holding the control socket can't be trusted, or None (a missing one just means no daemon)."""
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


def build_request(method: str, path: str, body=None) -> bytes:
    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    head = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n"
    if body is not None:
        head += f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
    return (head + "\r\n").encode("ascii") + payload


def _dechunk(body: bytes) -> bytes:
    out, rest = b"", body
    while rest:
        size_line, _, rest = rest.partition(b"\r\n")
        try:
            size = int(size_line.split(b";")[0].strip() or b"0", 16)
        except ValueError:
            break
        if size == 0:
            break
        out += rest[:size]
        rest = rest[size + 2:]
    return out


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
        name, value = name.strip().lower(), value.strip()
        if name == "content-length" and value.isdigit() and int(value) <= len(body):
            body = body[: int(value)]
        elif name == "transfer-encoding" and value.lower() == "chunked":
            body = _dechunk(body)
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


def parse_children(reply) -> list:
    """GET /remote/children's {path, children} as RemoteChilds."""
    children = reply.get("children") if isinstance(reply, dict) else None
    if not isinstance(children, list):
        raise ControlError("Unreadable listing from the Proton Drive background service")
    out = []
    for c in children:
        if not isinstance(c, dict) or not isinstance(c.get("name"), str) or c.get("state") not in STATES:
            raise ControlError("Unreadable listing from the Proton Drive background service")
        size = c.get("size")
        size = size if isinstance(size, int) and not isinstance(size, bool) else None
        out.append(RemoteChild(c["name"], c.get("type") == "folder", size, c["state"]))
    return out


class ControlClient:
    """HTTP over the daemon's user-only control socket, one connection per request."""

    CONNECT_TIMEOUT = 2.0
    READ_TIMEOUT = 60.0  # a listing reads from Proton Drive
    # A change has no limit: the daemon answers a keep once all of it is downloaded and a hide once its files are gone,
    # which takes as long as that takes (Proton Drive slows a large download down). Given up on, it went on in the
    # daemon all the same, while Apply stopped there: nothing after it was sent, and the selection wasn't recorded.

    def __init__(self, socket_path=None):
        self.socket_path = socket_path or control_socket_path()

    def request(self, method, path, body=None, timeout=READ_TIMEOUT) -> dict:
        """timeout: how long to wait for the answer, in seconds; None waits as long as the daemon takes."""
        unreachable = "Can't reach the Proton Drive background service"
        problem = socket_dir_problem(self.socket_path)
        if problem:
            raise Unreachable(problem)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.CONNECT_TIMEOUT)
            try:
                sock.connect(self.socket_path)
            except OSError as err:
                raise Unreachable(f"{unreachable} ({err.strerror or err})") from err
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
        except Unreachable:
            raise
        except OSError as err:
            raise ControlError(f"{unreachable} ({err})") from err
        finally:
            sock.close()
        return parse_response(b"".join(chunks))

    def children(self, rel_path):
        return parse_children(
            self.request("GET", "/remote/children?path=" + quote(rel_path, safe=""), timeout=self.READ_TIMEOUT))

    def hidden(self):
        items = self.request("GET", "/availability/hidden", timeout=self.READ_TIMEOUT).get("items")
        if not isinstance(items, list):
            raise ControlError("Unreadable reply from the Proton Drive background service")
        return [i["path"] for i in items if isinstance(i, dict) and isinstance(i.get("path"), str)]

    def availability(self, rel_path, action):
        return self.request("POST", "/availability", {"path": rel_path, "action": action}, timeout=None)


# ---- The window ----

try:
    from PyQt6.QtCore import QObject, Qt, pyqtSignal
    from PyQt6.QtGui import QAction
    from PyQt6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QMenu,
        QPushButton,
        QStyle,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # the logic above still imports, for its tests
    QT_IMPORT_ERROR = sys.exc_info()[1]
else:
    QT_IMPORT_ERROR = None

    PATH_ROLE = Qt.ItemDataRole.UserRole
    CHECK = {ON: Qt.CheckState.Checked, OFF: Qt.CheckState.Unchecked, MIXED: Qt.CheckState.PartiallyChecked}

    class _Bridge(QObject):
        """Signals from the worker threads, delivered on the window's thread."""

        opened = pyqtSignal(object, object, object)  # hidden list, top children, error
        listed = pyqtSignal(str, object, object)  # path, children, error
        progress = pyqtSignal(str)
        finished = pyqtSignal(object, object)  # notices, failure

    class ChooseFilesWindow(QWidget):
        # Over: closed, or hidden by Apply and all of it sent (or stopped at a failure)
        done = pyqtSignal()

        def __init__(self, client: ControlClient, release=None):
            super().__init__()
            self.client = client
            # Lets another Choose files window open, once this one is hidden and only sends what was applied
            self.release = release
            self.choice = None
            self.rows = {}  # path -> QTreeWidgetItem
            self.updating = False
            self.applying = False
            self.alone_when_listed = set()  # Folders "Only this folder" was asked for, still being listed
            self.stop = threading.Event()
            self.bridge = _Bridge()
            self.bridge.opened.connect(self._opened)
            self.bridge.listed.connect(self._listed)
            self.bridge.progress.connect(self._say)
            self.bridge.finished.connect(self._applied)

            self.setWindowTitle(TITLE)
            self.resize(560, 520)
            intro = QLabel("Ticked folders and files are kept on this computer. Unticked ones stay in Proton Drive only. "
                           "A folder with nothing in it ticked is kept empty (right-click: Only this folder).")
            intro.setWordWrap(True)
            self.tree = QTreeWidget()
            self.tree.setHeaderLabels(["Name", "Size"])
            self.tree.header().setStretchLastSection(False)
            self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            self.tree.itemExpanded.connect(self._expanded)
            self.tree.itemChanged.connect(self._changed)
            self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.tree.customContextMenuRequested.connect(self._menu)
            self.message = QLabel("Loading…")
            self.message.setWordWrap(True)
            self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.apply_button = QPushButton("Apply")
            self.apply_button.setDefault(True)
            self.apply_button.setEnabled(False)
            self.apply_button.clicked.connect(self.apply)
            self.cancel_button = QPushButton("Cancel")
            self.cancel_button.clicked.connect(self.close)
            buttons = QHBoxLayout()
            buttons.addWidget(self.message, 1)
            buttons.addWidget(self.cancel_button)
            buttons.addWidget(self.apply_button)
            layout = QVBoxLayout(self)
            layout.addWidget(intro)
            layout.addWidget(self.tree, 1)
            layout.addLayout(buttons)

            style = self.style()
            self.folder_icon = style.standardIcon(QStyle.StandardPixmap.SP_DirIcon)
            self.file_icon = style.standardIcon(QStyle.StandardPixmap.SP_FileIcon)
            self._run(self._open_in_background)

        @staticmethod
        def _run(target, *args):
            threading.Thread(target=target, args=args, daemon=True).start()

        # Opening: what is hidden, and the top of the drive

        def _open_in_background(self):
            try:
                hidden = self.client.hidden()
                children = self.client.children("")
            except Exception as err:  # a ControlError, or anything unforeseen: said in the window
                self.bridge.opened.emit(None, None, err)
                return
            self.bridge.opened.emit(hidden, children, None)

        def _opened(self, hidden, children, error):
            if error is not None:
                self.tree.setEnabled(False)
                if isinstance(error, Unreachable):
                    self._say(f"{error}. Is Proton Drive running? Open this window again once it is.")
                else:
                    self._say(f"Couldn't list Proton Drive: {error}")
                return
            self.choice = Choice(hidden)
            self.choice.ask("")
            self.choice.listed("", children)
            self._fill("")
            self._say("")
            self.apply_button.setEnabled(True)

        # The tree

        def _parent_row(self, path):
            return self.tree.invisibleRootItem() if path == "" else self.rows.get(path)

        def _fill(self, path):
            """The rows under the folder at `path`, as the choice knows them."""
            parent = self._parent_row(path)
            item = self.choice.item(path)
            if parent is None or item is None:
                return
            self.updating = True
            try:
                for old in parent.takeChildren():
                    self._forget(old)
                if item.listing == LOADING:
                    self._note(parent, "Loading…")
                elif item.listing == FAILED:
                    note = self._note(parent, f"Couldn't list this folder: {item.error}")
                    note.setToolTip(0, "Close the folder and open it again to try again")
                elif item.listing == LISTED:
                    if not item.children and parent is not self.tree.invisibleRootItem():
                        parent.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
                    ordered = sorted(
                        item.children,
                        key=lambda p: (not self.choice.item(p).folder, self.choice.item(p).name.casefold(), p),
                    )
                    for child in ordered:
                        self._add_row(parent, child)
            finally:
                self.updating = False
            self._refresh()

        def _note(self, parent, text):
            note = QTreeWidgetItem(parent, [text, ""])
            note.setFlags(Qt.ItemFlag.ItemIsEnabled)
            note.setForeground(0, self.palette().placeholderText())
            return note

        def _add_row(self, parent, path):
            item = self.choice.item(path)
            row = QTreeWidgetItem(parent, [item.name, "" if item.size is None else format_bytes(item.size)])
            row.setData(0, PATH_ROLE, path)
            row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            row.setIcon(0, self.folder_icon if item.folder else self.file_icon)
            row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if item.folder:
                row.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            row.setCheckState(0, CHECK[self.choice.tick(path)])
            self.rows[path] = row

        def _forget(self, row):
            path = row.data(0, PATH_ROLE)
            if path is not None:
                self.rows.pop(path, None)
            for i in range(row.childCount()):
                self._forget(row.child(i))

        def _refresh(self):
            """Every box as the choice shows it."""
            self.updating = True
            try:
                for path, row in self.rows.items():
                    state = CHECK[self.choice.tick(path)]
                    if row.checkState(0) != state:
                        row.setCheckState(0, state)
            finally:
                self.updating = False

        def _expanded(self, row):
            path = row.data(0, PATH_ROLE)
            if path is None or self.choice is None or not self.choice.ask(path):
                return
            self._fill(path)
            self._run(self._list_in_background, path)

        def _list_in_background(self, path):
            try:
                self.bridge.listed.emit(path, self.client.children(path), None)
            except Exception as err:
                self.bridge.listed.emit(path, None, str(err) or type(err).__name__)

        def _listed(self, path, children, error):
            if self.choice is None:
                return
            self.choice.listed(path, children, error)
            self._fill(path)
            if path in self.alone_when_listed:
                self.alone_when_listed.discard(path)
                if error is None:
                    self.only_folder(path)
                else:
                    self._say(f"Couldn't list {path}, so it can't be kept alone: {error}")

        # Only this folder: the folder here, empty

        def _menu_actions(self, path):
            item = self.choice.item(path) if self.choice is not None and path is not None else None
            if item is None or not item.folder or self.applying:
                return []
            action = QAction("Only this folder, nothing in it", self)
            action.setToolTip("Keeps the folder on this computer, empty: what it holds stays in Proton Drive only")
            action.triggered.connect(lambda: self.only_folder(path))
            return [action]

        def _menu(self, position):
            row = self.tree.itemAt(position)
            actions = self._menu_actions(row.data(0, PATH_ROLE) if row is not None else None)
            if actions:
                menu = QMenu(self)
                menu.addActions(actions)
                menu.exec(self.tree.viewport().mapToGlobal(position))

        def only_folder(self, path):
            item = self.choice.item(path)
            if item is None or self.applying:
                return
            if item.listing == LISTED:
                self.choice.only_folder(path)
                self._refresh()
                return
            # What it holds is to be listed first: opening it asks (again, if its listing failed)
            self.alone_when_listed.add(path)
            row = self.rows.get(path)
            if row is not None:
                if row.isExpanded():
                    self._expanded(row)
                else:
                    row.setExpanded(True)

        def _changed(self, row, column):
            if self.updating or column != 0 or self.choice is None:
                return
            path = row.data(0, PATH_ROLE)
            if path is None:
                return
            if not self.applying:
                self.choice.toggle(path)
            self._refresh()

        # Apply

        def _say(self, text):
            self.message.setText(text)

        def apply(self):
            if self.choice is None or self.applying:
                return
            if self.alone_when_listed:
                self._say(f"Listing {', '.join(sorted(self.alone_when_listed))} first…")
                return
            steps = self.choice.steps()
            # This computer's choice from now on, before anything is sent: applying the selection meanwhile (at
            # login) would otherwise undo a keep still downloading (the hourly run hid a folder that way). What
            # fails is tried again the next time the selection is applied.
            write_list(CHOSEN_LIST, chosen_after(self.choice, read_list(CHOSEN_LIST)))
            if not steps:
                self.close()
                return
            self.applying = True
            self.hide()
            if self.release is not None:
                self.release()
            self._run(self._apply_in_background, steps)

        def _apply_in_background(self, steps):
            notices, refused = [], []
            for number, step in enumerate(steps, 1):
                if self.stop.is_set():
                    return
                if step.action == "pin" and any(within(path, step.path) for path in refused):
                    continue  # A folder alone with something left in it (refused): its pin would download that
                self.bridge.progress.emit(step.going(number, len(steps)))
                try:
                    result = self.client.availability(step.path, step.action)
                except Exception as err:
                    self.bridge.finished.emit(notices, step.failed(str(err) or type(err).__name__))
                    return
                if step.action == "hide" and isinstance(result, dict) and result.get("refused"):
                    refused.append(step.path)
                notice = availability_notice(result)
                if notice:
                    notices.append(notice)
            if any(step.action != "hide" for step in steps):
                restore_git_checkouts()
            self.bridge.finished.emit(notices, None)

        def _applied(self, notices, failure):
            self.applying = False
            # Something to say (the window is gone): what failed (the rest was not sent) and what stayed
            lines = ([failure + " The rest wasn't changed."] if failure else []) + list(notices)
            if lines:
                notify(TITLE, "\n".join(lines))
            self.close()

        def closeEvent(self, event):
            # Nothing more is sent once the window closes; a change already sent finishes in the daemon
            self.stop.set()
            super().closeEvent(event)
            self.done.emit()


def notify(title, body):
    """A desktop notification, as the tray sends them; nothing happens without notify-send."""
    try:
        subprocess.Popen(["notify-send", "--app-name=Proton Drive", "--icon=net.leclei.ProtonDrive", title, body],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass


def restore_git_checkouts():
    """What came to this computer gets its .git back now if it is a git checkout (x86-64_setup's
    config/git_checkouts/), not at the next login. Nothing happens where that service isn't."""
    subprocess.run(["systemctl", "--user", "start", "--no-block", GIT_CHECKOUTS_SERVICE], check=False,
                   capture_output=True)


def _single_instance():
    """A lock held while the window is open; None when another one holds it."""
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    directory = runtime_dir if runtime_dir and os.path.isdir(runtime_dir) else "/tmp"
    # Upstream's lock name, kept on purpose: an older window still open holds the same lock.
    path = os.path.join(directory, f"protondrive-choose-files-{os.getuid()}.lock")
    lock = open(path, "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if QT_IMPORT_ERROR is not None:
        print(f"Choose files needs PyQt6 (python-pyqt6): {QT_IMPORT_ERROR}", file=sys.stderr)
        return 1
    lock = _single_instance()
    if lock is None:
        return 0  # already open
    app = QApplication(argv)
    app.setApplicationName("Choose files")
    app.setDesktopFileName(DESKTOP_FILE_NAME)
    # Hidden by Apply, the window still sends what was applied: it ends the app itself once over (done)
    app.setQuitOnLastWindowClosed(False)
    window = ChooseFilesWindow(ControlClient(os.environ.get("PROTONDRIVE_CONTROL_SOCKET") or None), release=lock.close)
    window.done.connect(app.quit)
    window.show()
    code = app.exec()
    lock.close()
    return code


if __name__ == "__main__":
    sys.exit(main())

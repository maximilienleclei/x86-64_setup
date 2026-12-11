#!/usr/bin/python
"""A folder as Android can store it: the names it refuses shown with look-alikes.

    x86-64-setup-syncthing-view <real folder>    (mounted at VIEW_DIR/<its name>)
    x86-64-setup-syncthing-view --unmount <real folder>   (a view a crash left mounted)
    x86-64-setup-syncthing-view --realize <real folder>   (names with look-alikes get the
                                                            real characters, when free)

Syncthing sends the desktop's folders to the Android devices, whose storage
refuses some characters in a name (":" above all: "Zelda II: The Adventure of
Link.nes"). This mounts a view of a real folder (FUSE) in which each such
character shows as its look-alike (VIEW_OF: ":" as "∶", the one the devices'
files already have), and Syncthing shares the view. What is written through it
gets the real character: a save a phone makes ("Zelda II∶ ....srm") lands as
"Zelda II: ....srm", the name RetroArch on Linux looks for. Names are mapped,
and the names a disc's index file holds (INDEXES: a .cue's tracks, an .m3u's
discs), which the devices read as their own files' names: the index shows them
with look-alikes (and its size, the mapped one). Anything else a file holds,
its times and its mode pass through as they are; an index written through the
view is kept as it comes (the devices make none).

A real name holding a look-alike itself ("a∶b", from before) would show as the
same name as a real "a:b": it isn't shown, and the journal says so once.

Everything happens in the real folder, as the user (no allow_other): only the
user's own processes see the view. When it stops, so does Syncthing, which
binds to it (x86-64-setup-syncthing-view@.service).
"""

import errno
import logging
import os
import re
import socket
import stat as stat_m
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("colon_view")

# What Android's storage refuses in a name -> what shows in its place
VIEW_OF = {
    ":": "∶",   # RATIO
    "*": "＊",  # The full-width forms
    "?": "？",
    '"': "＂",
    "<": "＜",
    ">": "＞",
    "|": "｜",
    "\\": "＼",
}
REAL_OF = {view: real for real, view in VIEW_OF.items()}
# Where each view is mounted: VIEW_DIR/<the real folder's name> (syncthing_configure.py's view_of())
VIEW_DIR = Path.home() / "app/Syncthing/view"


def view_of(real: Path) -> Path:
    return VIEW_DIR / real.name


def to_view(name: str) -> str:
    return "".join(VIEW_OF.get(c, c) for c in name)


def to_real(name: str) -> str:
    return "".join(REAL_OF.get(c, c) for c in name)


def shown(real_name: str) -> bool:
    """A real name with a look-alike in it would clash with the real character's: hidden."""
    return not any(c in REAL_OF for c in real_name)


# Disc index files: the names of the files they list are mapped as the files' are
INDEXES = (".cue", ".toc", ".gdi", ".m3u")
INDEX_MAX = 1 << 20  # Bytes: a bigger one isn't an index
_QUOTED = re.compile(r'"([^"\r\n]*)"')


def is_index(name: str) -> bool:
    return name.lower().endswith(INDEXES)


def index_to_view(name: str, data: bytes) -> bytes:
    """An index file's contents with the names it lists as the view shows them: an .m3u's
    lines (each a file; # lines are comments), the quoted names of a .cue, .toc or .gdi
    (only those: a .cue's "INDEX 01 00:02:00" keeps its colons), a .gdi's bare name too."""
    text = data.decode("utf-8", "surrogateescape")
    if name.lower().endswith(".m3u"):
        lines = text.split("\n")
        text = "\n".join(line if line.lstrip().startswith("#") else to_view(line) for line in lines)
    else:
        text = _QUOTED.sub(lambda m: '"' + to_view(m.group(1)) + '"', text)
        if name.lower().endswith(".gdi"):  # track lba type sector name offset: a name without spaces is bare
            lines = text.split("\n")
            for i, line in enumerate(lines):
                fields = line.split(" ")
                if len(fields) == 6 and '"' not in line:
                    fields[4] = to_view(fields[4])
                    lines[i] = " ".join(fields)
            text = "\n".join(lines)
    return text.encode("utf-8", "surrogateescape")


def realize(root: str) -> tuple[int, list[str]]:
    """Give each name in the folder holding a look-alike (made on a device before the view,
    synced as is) the real characters, where that name is free: the view shows it as it did.
    (renamed, the names left as they are: their real-character name is taken)."""
    renamed, clashes = 0, []
    for folder, dirs, files in os.walk(root, topdown=False):
        for name in dirs + files:
            if shown(name):
                continue
            real = os.path.join(folder, to_real(name))
            if os.path.lexists(real):
                clashes.append(os.path.join(folder, name))
                continue
            os.rename(os.path.join(folder, name), real)
            renamed += 1
    return renamed, clashes


def view_names(real_names: list[str]) -> list[tuple[str, str]]:
    """(view name, real name) of a folder's entries, those hidden left out."""
    return [(to_view(n), n) for n in real_names if shown(n)]


# --- The filesystem (pyfuse3: imported only to serve) ---

def serve(root: str, mountpoint: str) -> None:  # noqa: C901 (one class: the operations)
    import pyfuse3
    import trio

    said_hidden: set[str] = set()

    def fs_error(error: OSError):
        return pyfuse3.FUSEError(error.errno or errno.EIO)

    class ColonView(pyfuse3.Operations):
        enable_writeback_cache = False

        def __init__(self):
            super().__init__()
            self._paths: dict[int, set[str]] = {pyfuse3.ROOT_INODE: {root}}  # inode -> real paths
            self._lookups: dict[int, int] = {pyfuse3.ROOT_INODE: 1}
            self._mapped: dict[int, bytes] = {}  # fh -> an index's mapped contents (open to read)
            self._sizes: dict[tuple, int] = {}   # (inode, mtime, size) -> an index's mapped size

        # Inodes are the real ones: what the view shows of a file is the file
        def _path(self, inode: int) -> str:
            paths = self._paths.get(inode)
            if not paths:
                raise pyfuse3.FUSEError(errno.ENOENT)
            return next(iter(paths))

        def _child(self, parent: int, name: bytes) -> str:
            return os.path.join(self._path(parent), to_real(os.fsdecode(name)))

        def _remember(self, path: str, st: os.stat_result) -> None:
            self._paths.setdefault(st.st_ino, set()).add(path)

        def _index_contents(self, path: str, st: os.stat_result) -> bytes | None:
            """An index file's mapped contents (None: not an index)."""
            if not (stat_m.S_ISREG(st.st_mode) and is_index(path) and st.st_size <= INDEX_MAX):
                return None
            try:
                with open(path, "rb") as f:
                    return index_to_view(os.path.basename(path), f.read())
            except OSError:
                return None

        def _attrs(self, st: os.stat_result, path: str | None = None) -> "pyfuse3.EntryAttributes":
            entry = pyfuse3.EntryAttributes()
            for field in ("st_ino", "st_mode", "st_nlink", "st_uid", "st_gid", "st_rdev", "st_size",
                          "st_atime_ns", "st_mtime_ns", "st_ctime_ns"):
                setattr(entry, field, getattr(st, field))
            if path is not None and is_index(path):
                key = (st.st_ino, st.st_mtime_ns, st.st_size)
                if key not in self._sizes:
                    contents = self._index_contents(path, st)
                    self._sizes[key] = st.st_size if contents is None else len(contents)
                entry.st_size = self._sizes[key]
            entry.st_blksize = st.st_blksize
            entry.st_blocks = st.st_blocks
            entry.generation = 0
            entry.entry_timeout = 0  # The real folder changes under it (Proton Drive): asked each time
            entry.attr_timeout = 0
            return entry

        def _stat(self, path: str) -> os.stat_result:
            try:
                return os.lstat(path)
            except OSError as e:
                raise fs_error(e)

        def _entry(self, path: str) -> "pyfuse3.EntryAttributes":
            st = self._stat(path)
            if st.st_ino != pyfuse3.ROOT_INODE:
                self._remember(path, st)
                self._lookups[st.st_ino] = self._lookups.get(st.st_ino, 0) + 1
            return self._attrs(st, path)

        async def lookup(self, parent_inode, name, ctx=None):
            view = os.fsdecode(name)
            if view == ".":
                return self._attrs(self._stat(self._path(parent_inode)))
            if view == "..":
                return self._attrs(self._stat(os.path.dirname(self._path(parent_inode))))
            return self._entry(self._child(parent_inode, name))

        async def forget(self, inode_list):
            for inode, count in inode_list:
                left = self._lookups.get(inode, 0) - count
                if left > 0:
                    self._lookups[inode] = left
                elif inode != pyfuse3.ROOT_INODE:
                    self._lookups.pop(inode, None)
                    self._paths.pop(inode, None)

        async def getattr(self, inode, ctx=None):
            path = self._path(inode)
            return self._attrs(self._stat(path), path)

        async def setattr(self, inode, attr, fields, fh, ctx):
            path = self._path(inode)
            try:
                if fields.update_size:
                    if fh is not None:
                        os.ftruncate(fh, attr.st_size)
                    else:
                        os.truncate(path, attr.st_size)
                if fields.update_mode:
                    os.chmod(path, stat_m.S_IMODE(attr.st_mode))
                if fields.update_uid or fields.update_gid:
                    os.lchown(path, attr.st_uid if fields.update_uid else -1, attr.st_gid if fields.update_gid else -1)
                if fields.update_atime or fields.update_mtime:
                    st = os.lstat(path)
                    atime = attr.st_atime_ns if fields.update_atime else st.st_atime_ns
                    mtime = attr.st_mtime_ns if fields.update_mtime else st.st_mtime_ns
                    os.utime(path, ns=(atime, mtime), follow_symlinks=False)
            except OSError as e:
                raise fs_error(e)
            return self._attrs(self._stat(path), path)

        async def readlink(self, inode, ctx):
            try:
                return os.fsencode(to_view(os.readlink(self._path(inode))))
            except OSError as e:
                raise fs_error(e)

        async def opendir(self, inode, ctx):
            return inode

        async def readdir(self, inode, start_id, token):
            path = self._path(inode)
            try:
                names = sorted(os.listdir(path))
            except OSError as e:
                raise fs_error(e)
            for real in names:
                if not shown(real) and real not in said_hidden:
                    said_hidden.add(real)
                    log.warning(f"Not shown: {os.path.join(path, real)} (its name has a look-alike already)")
            entries = view_names(names)
            for index, (view, real) in enumerate(entries[start_id:], start_id):
                try:
                    st = os.lstat(os.path.join(path, real))
                except OSError:
                    continue
                if not pyfuse3.readdir_reply(token, os.fsencode(view), self._attrs(st, os.path.join(path, real)),
                                             index + 1):
                    break
                self._remember(os.path.join(path, real), st)
                self._lookups[st.st_ino] = self._lookups.get(st.st_ino, 0) + 1

        async def releasedir(self, fh):
            pass

        async def mkdir(self, parent_inode, name, mode, ctx):
            path = self._child(parent_inode, name)
            try:
                os.mkdir(path, mode & ~ctx.umask)
            except OSError as e:
                raise fs_error(e)
            return self._entry(path)

        async def rmdir(self, parent_inode, name, ctx):
            try:
                os.rmdir(self._child(parent_inode, name))
            except OSError as e:
                raise fs_error(e)

        async def unlink(self, parent_inode, name, ctx):
            path = self._child(parent_inode, name)
            try:
                inode = os.lstat(path).st_ino
                os.unlink(path)
            except OSError as e:
                raise fs_error(e)
            self._paths.get(inode, set()).discard(path)

        async def symlink(self, parent_inode, name, target, ctx):
            path = self._child(parent_inode, name)
            try:
                os.symlink(to_real(os.fsdecode(target)), path)
            except OSError as e:
                raise fs_error(e)
            return self._entry(path)

        async def rename(self, parent_inode_old, name_old, parent_inode_new, name_new, flags, ctx):
            old, new = self._child(parent_inode_old, name_old), self._child(parent_inode_new, name_new)
            if flags & pyfuse3.RENAME_EXCHANGE:
                raise pyfuse3.FUSEError(errno.EINVAL)
            try:
                if flags & pyfuse3.RENAME_NOREPLACE and os.path.lexists(new):
                    raise pyfuse3.FUSEError(errno.EEXIST)
                inode = os.lstat(old).st_ino
                os.rename(old, new)
            except OSError as e:
                raise fs_error(e)
            paths = self._paths.setdefault(inode, set())
            paths.discard(old)
            paths.add(new)
            # What was below a renamed folder is below its new name now
            for other, known in self._paths.items():
                moved = {new + p[len(old):] if p.startswith(old + os.sep) else p for p in known}
                if moved != known:
                    self._paths[other] = moved

        async def link(self, inode, new_parent_inode, new_name, ctx):
            path = self._child(new_parent_inode, new_name)
            try:
                os.link(self._path(inode), path)
            except OSError as e:
                raise fs_error(e)
            return self._entry(path)

        async def open(self, inode, flags, ctx):
            path = self._path(inode)
            try:
                fd = os.open(path, flags & ~os.O_CREAT)
            except OSError as e:
                raise fs_error(e)
            if flags & os.O_ACCMODE == os.O_RDONLY:
                contents = self._index_contents(path, self._stat(path))
                if contents is not None:
                    self._mapped[fd] = contents
            # An index's mapped contents aren't the real file's pages
            return pyfuse3.FileInfo(fh=fd, direct_io=fd in self._mapped)

        async def create(self, parent_inode, name, mode, flags, ctx):
            path = self._child(parent_inode, name)
            try:
                fd = os.open(path, flags | os.O_CREAT | os.O_TRUNC, mode & ~ctx.umask)
            except OSError as e:
                raise fs_error(e)
            return pyfuse3.FileInfo(fh=fd), self._entry(path)

        async def read(self, fh, off, size):
            if fh in self._mapped:
                return self._mapped[fh][off:off + size]
            try:
                return os.pread(fh, size, off)
            except OSError as e:
                raise fs_error(e)

        async def write(self, fh, off, buf):
            try:
                return os.pwrite(fh, buf, off)
            except OSError as e:
                raise fs_error(e)

        async def fsync(self, fh, datasync):
            try:
                (os.fdatasync if datasync else os.fsync)(fh)
            except OSError as e:
                raise fs_error(e)

        async def flush(self, fh):
            pass

        async def release(self, fh):
            self._mapped.pop(fh, None)
            try:
                os.close(fh)
            except OSError as e:
                raise fs_error(e)

        async def statfs(self, ctx):
            st = os.statvfs(root)
            result = pyfuse3.StatvfsData()
            for field in ("f_bsize", "f_frsize", "f_blocks", "f_bfree", "f_bavail", "f_files", "f_ffree",
                          "f_favail", "f_namemax"):
                setattr(result, field, getattr(st, field))
            return result

    options = set(pyfuse3.default_options)
    options.add("fsname=x86-64-setup-syncthing-view")
    pyfuse3.init(ColonView(), mountpoint, options)
    notify_ready()  # Mounted: the service is up (Syncthing starts after it)
    try:
        trio.run(pyfuse3.main)
    finally:
        pyfuse3.close(unmount=True)


def notify_ready() -> None:
    """systemd's Type=notify: READY=1 on its socket, when it gave one."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(address)
        sock.sendall(b"READY=1")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(sys.argv) == 3 and sys.argv[1] == "--realize":
        renamed, clashes = realize(os.path.abspath(sys.argv[2]))
        log.info(f"{renamed} names given their real characters")
        for clash in clashes:
            log.warning(f"Left as it is (its real-character name is taken): {clash}")
        return
    if len(sys.argv) == 3 and sys.argv[1] == "--unmount":
        mountpoint = view_of(Path(os.path.abspath(sys.argv[2])))
        if os.path.ismount(mountpoint) or not os.access(mountpoint, os.F_OK):
            subprocess.run(["fusermount3", "-uz", str(mountpoint)], check=False, stderr=subprocess.DEVNULL)
        return
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: x86-64-setup-syncthing-view <real folder> [<mount point>]")
    root = os.path.abspath(sys.argv[1])
    mountpoint = os.path.abspath(sys.argv[2]) if len(sys.argv) == 3 else str(view_of(Path(root)))
    if not os.path.isdir(root):
        sys.exit(f"{root} isn't there (Proton Drive not ready?)")
    os.makedirs(mountpoint, exist_ok=True)
    serve(root, mountpoint)


if __name__ == "__main__":
    main()

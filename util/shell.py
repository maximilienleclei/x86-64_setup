import fcntl
import inspect
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from config.hosts import HostName as HostName  # re-exported for the steps
from util.build_logging import redact_command, run_logged_command

logger = logging.getLogger(__name__)

# Root of this repository checkout (the directory containing build.py).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Where the new system is assembled. Everything a step writes goes below this
# directory; ``build_path()``, ``user_home()``, ``chroot()`` and
# ``chroot_user()`` all read it at call time, so test redirect a whole build
# by replacing this one value (see ``util/testing.py``).
BUILD_ROOT = Path("/mnt/build")


BUILD_LOCK = Path("/run/x86-64-setup-build.lock")


def acquire_build_lock(path: Path = BUILD_LOCK):
    """Hold the build lock until this process ends, or return None if another
    build holds it. Two builds share /mnt/build: the cleanup of one kills the
    other's commands and unmounts its tree (2026-12-01)."""
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def mounts_under(path: Path, mountinfo: Path = Path("/proc/self/mountinfo")) -> list[str]:
    """Mount points at ``path`` or below it, from the kernel's mount table.

    A directory that still has a mount below it must never be deleted
    recursively: ``rm -r`` goes through a bind mount and deletes the files it
    shows, which for /mnt/build are the persisted directories (2026-12-01).
    """
    root = str(path).rstrip("/")
    found = []
    for line in mountinfo.read_text().splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        # Field 5 is the mount point; the kernel writes a space as \040.
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4])
        if point == root or point.startswith(root + "/"):
            found.append(point)
    return found


def holds_only_folders(path: Path) -> bool:
    """Whether ``path`` is a folder whose tree has folders alone: no file, no link, nothing mounted.

    Such a tree can go with ``os.rmdir``, deepest folder first, which never deletes a file.
    """
    if path.is_symlink() or not path.is_dir() or mounts_under(path):
        return False
    for folder, folders, files in path.walk():
        if files or any((folder / name).is_symlink() for name in folders):
            return False
    return True


def get_call_stack() -> str:
    """Get a formatted call stack for debugging."""
    frames = inspect.stack()
    # Skip the first 2: get_call_stack() itself and run_cmd()
    caller_frames = frames[2:]
    call_chain = []
    for frame_info in caller_frames:
        func_name = frame_info.function
        file_name = frame_info.filename.split('/')[-1]
        line_no = frame_info.lineno
        call_chain.append(f"{file_name}:{func_name}:{line_no}")
    return " -> ".join(call_chain)


@dataclass
class CommandInfo:
    returncode: int
    command: str
    call_stack: str | None = None
    output: str = ""


class CommandError(RuntimeError):
    """A build command returned a non-zero exit status.

    ``build.py`` reports it and still runs the cleanup step. Code that can
    continue after a failure passes ``check=False`` and reads ``returncode``
    instead of catching this.
    """

    def __init__(self, command: str, returncode: int) -> None:
        self.command = command
        self.returncode = returncode
        super().__init__(
            f"Command failed with exit status {returncode}: "
            f"{redact_command(command)}"
        )


def run_cmd(command: str, check: bool = True) -> CommandInfo:
    """Execute a shell command with logging.

    Raises ``CommandError`` when the command fails, unless ``check=False``.
    """
    safe_command = redact_command(command)
    logger.debug(f"Executing: {safe_command}")
    raw_cmd_info = run_logged_command(command)
    call_stack = get_call_stack()
    cmd_info = CommandInfo(
        returncode=raw_cmd_info.returncode,
        command=command,
        call_stack=call_stack,
        output=getattr(raw_cmd_info, "stdout", None) or "",
    )
    if cmd_info.returncode == 0:
        logger.info(f"\033[92m✓\033[0m {safe_command}")
    else:
        logger.info(f"\033[91m✗\033[0m {safe_command}")
        logger.error(f"Call stack: {call_stack}")
        if check:
            raise CommandError(command, cmd_info.returncode)
    return cmd_info


def chroot(command: str, check: bool = True) -> CommandInfo:
    """Execute a command inside the chroot environment."""
    return run_cmd(f"arch-chroot {BUILD_ROOT} {command}", check)


def _single_quoted(text: str) -> str:
    """Quote ``text`` as one shell word (always with single quotes)."""
    return "'" + text.replace("'", "'\"'\"'") + "'"


def chroot_user(command: str, username: str, check: bool = True) -> CommandInfo:
    """Execute a shell command as ``username`` inside the chroot environment.

    ``command`` is passed to the user's shell as written: it may contain
    pipes, ``&&`` and any kind of quotes.
    """
    return run_cmd(
        f"arch-chroot {BUILD_ROOT} su - {username} -c {_single_quoted(command)}",
        check,
    )


def write_file(path: Path | str, content: str, mode: int | None = None) -> None:
    """Write content to a file, creating parent directories if needed.

    Args:
        path: Absolute path to write to (use BUILD_ROOT / "path" for chroot paths)
        content: Content to write
        mode: Optional file mode (e.g., 0o755 for executable)
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    if mode is not None:
        path.chmod(mode)
    logger.info(f"\033[92m✓\033[0m wrote {path}")


def build_path(path: str) -> Path:
    """Convert an absolute path to its location in the build root.

    Example: build_path("/etc/hostname") -> Path("/mnt/build/etc/hostname")
    """
    # Strip leading slash to avoid Path joining issues
    return BUILD_ROOT / path.lstrip("/")


def user_home(username: str) -> Path:
    """Get the path to a user's home directory in the build root."""
    return BUILD_ROOT / "home" / username


def remove_path(*paths: Path) -> None:
    """Delete each file or symlink (including a dangling symlink) if present.

    Directories are not removed. Use this instead of spelling out
    ``if path.exists() or path.is_symlink(): path.unlink()``.
    """
    for path in paths:
        if path.is_symlink() or path.exists():
            path.unlink()


def read_project_file(source: str) -> str:
    """Return the text of a repository file, e.g. "config/system/Plasma/x.sh".

    Use this for the few payloads that need a value filled in before they
    are written: placeholders look like ``@TARGET_OUTPUT@`` and are replaced
    with ``.replace("@TARGET_OUTPUT@", value)``.
    """
    return (PROJECT_ROOT / source).read_text()


def copy_project_file(
    source: str,
    destination: Path | str,
    mode: int | None = None,
) -> None:
    """Copy a text file from this repository to ``destination``.

    Args:
        source: Path relative to the repository root, e.g. "config/app/Steam/Steam.sh".
        destination: Absolute host-side path, normally ``build_path("/...")``.
        mode: Optional file mode (0o755 for anything that must be executable).
    """
    write_file(destination, read_project_file(source), mode=mode)


def enable_unit(unit_dir: Path, target: str, unit: str) -> None:
    """Enable a systemd unit by creating its ``.wants`` link.

    ``systemctl --user enable`` cannot run inside the build chroot, so user
    units are enabled by writing the link ``systemctl`` would create:
    ``<unit_dir>/<target>.wants/<unit> -> ../<unit>``.

    Args:
        unit_dir: Directory holding the unit file, e.g.
            ``build_path("/etc/systemd/user")``.
        target: The unit's ``WantedBy=`` target, e.g. "graphical-session.target".
        unit: Unit file name, e.g. "syncthing.service".
    """
    link = unit_dir / f"{target}.wants" / unit
    link.parent.mkdir(parents=True, exist_ok=True)
    remove_path(link)
    link.symlink_to(f"../{unit}")

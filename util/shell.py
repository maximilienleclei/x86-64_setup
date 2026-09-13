import logging
import sys
import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from util.build_logging import redact_command, run_logged_command

logger = logging.getLogger(__name__)

# Build root path constant
BUILD_ROOT = Path("/mnt/build")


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


def run_cmd(command: str, exit_on_non_zero_returncode: bool = True) -> CommandInfo:
    """Execute a shell command with logging."""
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
        if exit_on_non_zero_returncode:
            sys.exit(1)
    return cmd_info


def chroot(command: str, exit_on_non_zero_returncode: bool = True) -> CommandInfo:
    """Execute a command inside the chroot environment."""
    return run_cmd(f"arch-chroot /mnt/build {command}", exit_on_non_zero_returncode)


def chroot_user(command: str, username: str, exit_on_non_zero_returncode: bool = True) -> CommandInfo:
    """Execute a command as a specific user inside the chroot environment."""
    return run_cmd(f"arch-chroot /mnt/build su - {username} -c '{command}'", exit_on_non_zero_returncode)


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


HostName = Literal["desktop", "macbook", "deck", "legion"]

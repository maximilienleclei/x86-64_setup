import subprocess
import logging
import sys
import inspect
from dataclasses import dataclass

logger = logging.getLogger(__name__)


def get_call_stack() -> str:
    # Get all frames in the call stack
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
    stdout: str
    stderr: str
    command: str
    call_stack: str = None


def run_cmd(command: str, exit_on_non_zero_returncode: bool = True) -> CommandInfo:
    logger.debug(f"Executing: {command}")
    raw_cmd_info = subprocess.run(command, shell=True, capture_output=True, text=True)
    call_stack = get_call_stack()
    cmd_info = CommandInfo(
        returncode=raw_cmd_info.returncode,
        stdout=raw_cmd_info.stdout,
        stderr=raw_cmd_info.stderr,
        command=command,
        call_stack=call_stack,
    )
    # Log command output so it's visible to the user
    if cmd_info.stdout.strip():
        logger.info(f"Output:\n{cmd_info.stdout}")
    # Log stderr output even on success (warnings, etc)
    if cmd_info.stderr.strip():
        logger.info(f"Stderr:\n{cmd_info.stderr}")
    # Log success or failure status
    if cmd_info.returncode == 0:
        logger.info(f"\033[92m✓\033[0m {command}")
    else:
        logger.info(f"\033[91m✗\033[0m {command}")
        logger.error(f"Call stack: {call_stack}")
        if exit_on_non_zero_returncode:
            sys.exit(1)
    return cmd_info


def get_partition(disk: str, num: int) -> str:
    # Returns partition path (e.g., disk="/dev/nvme0n1", num=2 -> "/dev/nvme0n1p2")
    # /dev/disk/by-id/nvme-XXX -> /dev/disk/by-id/nvme-XXX-part2
    if "/disk/by-id/" in disk:
        return f"{disk}-part{num}"
    # /dev/nvme0n1 -> /dev/nvme0n1p2
    if "nvme" in disk:
        return f"{disk}p{num}"
    # /dev/sda -> /dev/sda2
    return f"{disk}{num}"

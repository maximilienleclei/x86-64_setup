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
    command: str
    call_stack: str = None


def run_cmd(command: str, exit_on_non_zero_returncode: bool = True) -> CommandInfo:
    logger.debug(f"Executing: {command}")
    # Output goes directly to screen, no capturing - allows interactive commands to work
    raw_cmd_info = subprocess.run(command, shell=True, stdout=None, stderr=None)
    call_stack = get_call_stack()
    cmd_info = CommandInfo(
        returncode=raw_cmd_info.returncode,
        command=command,
        call_stack=call_stack,
    )
    # Log success or failure status
    if cmd_info.returncode == 0:
        logger.info(f"\033[92m✓\033[0m {command}")
    else:
        logger.info(f"\033[91m✗\033[0m {command}")
        logger.error(f"Call stack: {call_stack}")
        if exit_on_non_zero_returncode:
            sys.exit(1)
    return cmd_info


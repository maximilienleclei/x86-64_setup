import subprocess
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    command: str

    @property
    def succeeded(self) -> bool:
        return self.returncode == 0


class ShellError(Exception):
    def __init__(self, result: CommandResult):
        super().__init__(f"Command failed: {result.command}")


def run(command: str) -> CommandResult:
    logger.debug(f"Executing: {command}")
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    cmd_result = CommandResult(
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        command=command,
    )
    if cmd_result.succeeded:
        logger.info(f"\033[92m✓\033[0m {command}")
    else:
        logger.info(f"\033[91m✗\033[0m {command}")
    return cmd_result

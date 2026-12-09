import logging
import re
import subprocess
from typing import Literal

logger = logging.getLogger(__name__)

CachyosRepoTier = Literal["znver4", "v4", "v3", "generic"]


def _command_output(command: list[str]) -> str:
    """Return a command's stdout without making CPU detection fatal."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
        )
    except OSError:
        return ""
    return result.stdout


def _native_cpu_target() -> str | None:
    """Return GCC's native CPU target when GCC is available."""
    output = _command_output(["gcc", "-march=native", "-Q", "--help=target"])
    match = re.search(r"^\s+-march=\s+(\S+)\s*$", output, re.MULTILINE)
    return match.group(1) if match else None


def _select_cachyos_repo_tier(
    native_target: str | None,
    loader_output: str,
) -> CachyosRepoTier:
    """Map CPU capability output to CachyOS's repository tier names."""
    if native_target in {"znver4", "znver5"}:
        # CachyOS currently publishes Zen 5 packages in the znver4 repo.
        return "znver4"

    for feature, tier in (("x86-64-v4", "v4"), ("x86-64-v3", "v3")):
        supported = re.search(
            rf"^\s*{re.escape(feature)}\s+\(supported,\s*searched\)",
            loader_output,
            re.MULTILINE,
        )
        if supported:
            return tier  # type: ignore[return-value]

    return "generic"


def _detect_cachyos_repo_tier() -> CachyosRepoTier:
    """Detect the best CachyOS tier, with a safe generic fallback."""
    loader_output = _command_output(["/lib/ld-linux-x86-64.so.2", "--help"])
    tier = _select_cachyos_repo_tier(_native_cpu_target(), loader_output)
    logger.info(f"Selected CachyOS repository tier: {tier}")
    return tier

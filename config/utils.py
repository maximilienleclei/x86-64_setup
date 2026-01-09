import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def detect_hostname() -> str:
    cmd_info = run_cmd("test -L /dev/disk/by-id/nvme-KINGSTON_SNV3S2000G_50026B7785C93D6A && echo desktop", exit_on_non_zero_returncode=False)
    if "desktop" in cmd_info.stdout:
        return "desktop"

    cmd_info = run_cmd("grep -q Jupiter /sys/class/dmi/id/product_name && echo deck", exit_on_non_zero_returncode=False)
    if "deck" in cmd_info.stdout:
        return "deck"

    return "laptop"

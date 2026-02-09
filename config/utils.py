import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def detect_hostname() -> str:
    # Check if desktop (specific NVMe drive exists)
    cmd_info = run_cmd("test -L /dev/disk/by-id/nvme-KINGSTON_SNV3S2000G_50026B7785C93D6A", exit_on_non_zero_returncode=False)
    if cmd_info.returncode == 0:
        return "desktop"

    # Check if Steam Deck (Jupiter in product name)
    cmd_info = run_cmd("grep -q Jupiter /sys/class/dmi/id/product_name", exit_on_non_zero_returncode=False)
    if cmd_info.returncode == 0:
        return "deck"

    return "laptop13"

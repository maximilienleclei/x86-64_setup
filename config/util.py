import logging
from util.shell import run_cmd

logger = logging.getLogger(__name__)


def detect_hostname() -> str:
    # Check if desktop (specific NVMe drive exists)
    cmd_info = run_cmd("test -L /dev/disk/by-id/nvme-KINGSTON_SNV3S2000G_50026B7785C93D6A", exit_on_non_zero_returncode=False)
    if cmd_info.returncode == 0:
        return "desktop"

    # Check if Lenovo Legion Pro 7 16AFR10H (DMI product name)
    cmd_info = run_cmd(
        "grep -qiE '16AFR10H|Legion Pro 7' /sys/class/dmi/id/product_name",
        exit_on_non_zero_returncode=False,
    )
    if cmd_info.returncode == 0:
        return "legion"

    # Check if Steam Deck (Jupiter in product name)
    cmd_info = run_cmd("grep -q Jupiter /sys/class/dmi/id/product_name", exit_on_non_zero_returncode=False)
    if cmd_info.returncode == 0:
        return "deck"

    # Check the validated MacBook Pro 14,1 identity.
    cmd_info = run_cmd(
        "grep -q 'MacBookPro14,1' /sys/class/dmi/id/product_name",
        exit_on_non_zero_returncode=False,
    )
    if cmd_info.returncode == 0:
        return "macbook"

    # Legion is the only remaining supported host and the safest fallback.
    return "legion"

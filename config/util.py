import logging
from util.shell import run_cmd

logger = logging.getLogger(__name__)


def detect_hostname() -> str:
    # Check if desktop (specific NVMe drive exists)
    cmd_info = run_cmd("test -L /dev/disk/by-id/nvme-KINGSTON_SNV3S2000G_50026B7785C93D6A", check=False)
    if cmd_info.returncode == 0:
        return "desktop"

    # Check if Lenovo Legion Pro 7 16AFR10H (Lenovo puts the model in
    # product_version; its product_name is only a code, 83RU)
    cmd_info = run_cmd(
        "grep -q 16AFR10H /sys/class/dmi/id/product_version",
        check=False,
    )
    if cmd_info.returncode == 0:
        return "legion"

    # Check if Steam Deck (Jupiter in product name)
    cmd_info = run_cmd("grep -q Jupiter /sys/class/dmi/id/product_name", check=False)
    if cmd_info.returncode == 0:
        return "deck"

    # Check the validated MacBook Pro 14,1 identity.
    cmd_info = run_cmd(
        "grep -q 'MacBookPro14,1' /sys/class/dmi/id/product_name",
        check=False,
    )
    if cmd_info.returncode == 0:
        return "macbook"

    # Never guess: the host decides which disk an install erases, and whose
    # SSH keys the system lets in (config/home/.ssh/authorized_keys).
    raise RuntimeError(
        "Unknown machine: none of this repository's hosts matches its hardware "
        '(config/util.py; doc/RECIPES.md, "Add a host").'
    )

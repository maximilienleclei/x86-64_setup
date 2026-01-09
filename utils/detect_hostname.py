import logging
from src import shell

logger = logging.getLogger(__name__)


def detect_hostname() -> str:
    result = shell.run("test -L /dev/disk/by-id/nvme-KINGSTON_SNV3S2000G_50026B7785C93D6A && echo desktop")
    if result.succeeded and "desktop" in result.stdout:
        return "desktop"

    result = shell.run("grep -q Jupiter /sys/class/dmi/id/product_name && echo deck")
    if result.succeeded and "deck" in result.stdout:
        return "deck"

    return "laptop"

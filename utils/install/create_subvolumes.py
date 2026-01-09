import logging
from utils.shell import run
from utils.boot import SUBVOLUMES

logger = logging.getLogger(__name__)


def create_subvolumes(mount_point: str) -> bool:
    for subvol_name, subvol_mount in SUBVOLUMES.items():
        if not subvol_mount:
            continue
        path = f"{mount_point}{subvol_name}"
        logger.info(f"Creating {subvol_name}...")
        result = run(f"btrfs subvolume create {path}")
        if not result.succeeded:
            logger.error(f"Failed to create {subvol_name}")
            return False
    return True

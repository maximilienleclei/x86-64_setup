import logging
from utils.shell import run_cmd
from utils.boot import SUBVOLUMES

logger = logging.getLogger(__name__)


def create_subvolumes(mount_point: str):
    for subvol_name, subvol_mount in SUBVOLUMES.items():
        if not subvol_mount:
            continue
        path = f"{mount_point}{subvol_name}"
        logger.info(f"Creating {subvol_name}...")
        run_cmd(f"btrfs subvolume create {path}")

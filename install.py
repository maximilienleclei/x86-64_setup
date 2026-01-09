import logging
from utils import run_cmd
from utils.install import create_subvolumes, setup_main_disk
from config.loader import load_config
from config.utils import detect_hostname

logger = logging.getLogger(__name__)


if __name__ == "__main__":
    hostname = detect_hostname()
    logger.info(f"Detected hostname: {hostname}")
    config = load_config(hostname)
    setup_main_disk(config.main_disk)
    mount_point = "/mnt"
    run_cmd(f"mount /dev/mapper/root {mount_point}")
    create_subvolumes(mount_point)
    run_cmd(f"btrfs subvolume snapshot {mount_point}/@ {mount_point}/@clean")
    logger.info("CachyOS installation complete!")

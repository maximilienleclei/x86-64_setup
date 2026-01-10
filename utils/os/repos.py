import logging
from utils.shell import run_cmd

logger = logging.getLogger(__name__)


def configure_repos():
    logger.info("Downloading CachyOS repository manager...")
    run_cmd("curl https://mirror.cachyos.org/cachyos-repo.tar.xz -o /tmp/cachyos-repo.tar.xz")

    logger.info("Extracting repository manager...")
    run_cmd("tar xvf /tmp/cachyos-repo.tar.xz -C /tmp")

    logger.info("Installing CachyOS repositories...")
    run_cmd("cd /tmp/cachyos-repo && ./cachyos-repo.sh --install")

    logger.info("Cleaning up...")
    run_cmd("rm -rf /tmp/cachyos-repo /tmp/cachyos-repo.tar.xz")

    logger.info("CachyOS repositories configured successfully")

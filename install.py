import logging
from src import shell
from src.detect import detect_hostname
from src.persistence import SUBVOLUMES
from config.loader import load_config

logger = logging.getLogger(__name__)


def create_subvolumes() -> bool:
    pass

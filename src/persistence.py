import tomllib
import logging
from pathlib import Path
from src import shell

logger = logging.getLogger(__name__)

# Subvolume names mapped to their mount points (None if not mounted)
SUBVOLUMES = {
    "@": "/",
    "@clean": None,
    "@persist": "/persist"
}

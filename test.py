"""Run the unit test quietly.

    python test.py                 # everything (about 20 seconds)
    python test.py registry        # only test/test_*registry*.py
    python test.py -v smoke        # verbose

The test never touch the real system: no root, no network, no disks.
Equivalent without this helper: ``python -m unittest discover -s test``.
"""

import logging
import os
import sys
import unittest
from pathlib import Path

# Keep bytecode out of the (Proton Drive-synced) checkout, like build.py does.
if not os.environ.get("PYTHONPYCACHEPREFIX"):
    sys.pycache_prefix = str(Path.home() / ".cache/python")

PROJECT_ROOT = Path(__file__).resolve().parent


def main() -> int:
    arguments = sys.argv[1:]
    verbose = "-v" in arguments
    words = [argument for argument in arguments if argument != "-v"]
    pattern = f"test_*{words[0]}*.py" if words else "test_*.py"

    os.chdir(PROJECT_ROOT)
    sys.path.insert(0, str(PROJECT_ROOT))
    from util.testing import no_network

    no_network()
    suite = unittest.defaultTestLoader.discover("test", pattern=pattern)

    if not verbose:
        # Importing build.py configures DEBUG logging to the terminal. Drop
        # that output; test failures are still reported in full.
        root = logging.getLogger()
        for handler in list(root.handlers):
            root.removeHandler(handler)
        root.addHandler(logging.NullHandler())

    result = unittest.TextTestRunner(verbosity=2 if verbose else 1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())

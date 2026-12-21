"""The unit tests (python test.py). A regular package, so that it wins over
Python's own test package where that one is installed."""

from util.testing import no_network

no_network()

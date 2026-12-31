"""Run the unit test quietly.

    python test.py                 # everything, its test classes side by side (about 15 seconds)
    python test.py registry        # only test/test_*registry*.py
    python test.py -v smoke        # verbose
    python test.py -j1             # one class after the other, in this process

The test never touch the real system: no root, no network, no disks.
Equivalent without this helper: ``python -m unittest discover -s test``.

Each test class runs whole in one of a pool of fresh processes (forkserver: nothing this one
has imported or started is shared, Qt included), which find the test as this one does: a
class keeps its setUpClass and its order, classes share no state. The slowest classes are
started first (SLOW), so that they don't end the run alone.
"""

import io
import logging
import multiprocessing
import os
import sys
import time
import unittest
from pathlib import Path

# Keep bytecode out of the (Proton Drive-synced) checkout, like build.py does.
if not os.environ.get("PYTHONPYCACHEPREFIX"):
    sys.pycache_prefix = str(Path.home() / ".cache/python")

PROJECT_ROOT = Path(__file__).resolve().parent
# Test modules whose classes take seconds: started first
SLOW = ("test_digital_play_interface", "test_pi_remote", "test_screen_profile", "test_jellyfin_mirror",
        "test_lint", "test_disk_password", "test_adb_tunnel")

_UNITS: dict[str, list[unittest.TestCase]] = {}
_VERBOSE = False


def _discover(pattern: str, verbose: bool) -> unittest.TestSuite:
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
    return suite


def _cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _cases(test)
        else:
            yield test


def _units(suite) -> dict[str, list[unittest.TestCase]]:
    """The tests grouped by class, in their order, the slow modules' first."""
    groups: dict[str, list[unittest.TestCase]] = {}
    for case in _cases(suite):
        groups.setdefault(f"{type(case).__module__}.{type(case).__qualname__}", []).append(case)

    def rank(name: str) -> int:
        module = name.split(".")[0]
        return SLOW.index(module) if module in SLOW else len(SLOW)

    return {name: groups[name] for name in sorted(groups, key=rank)}


def _start_worker(pattern: str, verbose: bool) -> None:
    global _UNITS, _VERBOSE
    _VERBOSE = verbose
    _UNITS = _units(_discover(pattern, verbose))


def _run_unit(name: str) -> dict:
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2 if _VERBOSE else 0).run(
        unittest.TestSuite(_UNITS[name]))
    return {
        "run": result.testsRun,
        "failures": [(str(test), text) for test, text in result.failures],
        "errors": [(str(test), text) for test, text in result.errors],
        "skipped": len(result.skipped),
        "expected": len(result.expectedFailures),
        "unexpected": [str(test) for test in result.unexpectedSuccesses],
        "output": stream.getvalue() if _VERBOSE else "",
    }


def _report(results: list[dict], seconds: float) -> bool:
    out = sys.stderr
    for kind in ("errors", "failures"):
        for result in results:
            for test, text in result[kind]:
                out.write("=" * 70 + f"\n{'ERROR' if kind == 'errors' else 'FAIL'}: {test}\n" + "-" * 70 + f"\n{text}\n")
    failures = sum(len(r["failures"]) for r in results)
    errors = sum(len(r["errors"]) for r in results)
    unexpected = sum(len(r["unexpected"]) for r in results)
    details = [f"{name}={count}" for name, count in (
        ("failures", failures), ("errors", errors), ("skipped", sum(r["skipped"] for r in results)),
        ("expected failures", sum(r["expected"] for r in results)), ("unexpected successes", unexpected))
        if count]
    ok = not (failures or errors or unexpected)
    out.write("-" * 70 + f"\nRan {sum(r['run'] for r in results)} tests in {seconds:.3f}s\n\n")
    out.write(("OK" if ok else "FAILED") + (f" ({', '.join(details)})" if details else "") + "\n")
    return ok


def main() -> int:
    arguments = sys.argv[1:]
    verbose = "-v" in arguments
    words = [argument for argument in arguments if argument not in ("-v", "-j1")]
    pattern = f"test_*{words[0]}*.py" if words else "test_*.py"
    start = time.perf_counter()

    if "-j1" in arguments:
        result = unittest.TextTestRunner(verbosity=2 if verbose else 1).run(_discover(pattern, verbose))
        return 0 if result.wasSuccessful() else 1

    names = list(_units(_discover(pattern, verbose)))
    workers = max(1, min(os.cpu_count() or 1, len(names)))
    context = multiprocessing.get_context("forkserver")
    with context.Pool(workers, initializer=_start_worker, initargs=(pattern, verbose)) as pool:
        results = []
        for result in pool.imap_unordered(_run_unit, names):
            results.append(result)
            if result["output"]:
                sys.stderr.write(result["output"])
    return 0 if _report(results, time.perf_counter() - start) else 1


if __name__ == "__main__":
    sys.exit(main())

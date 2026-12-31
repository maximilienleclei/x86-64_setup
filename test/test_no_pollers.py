"""No permanent poller (AGENTS.md, rule 14): nothing wakes on a schedule for as long as the machine runs, but a
daily job and the few listed here, each with why.

Two kinds are looked for: a systemd timer firing more often than daily, and a `while True` loop that sleeps (Python,
shell). A temporary wait is fine (a start waiting for a server, with a deadline; a pause after an event for its
burst to settle; a retry that ends once a service is back): such a loop is listed below with what ends it, so that a
new one is seen, and justified, before it is committed.
"""

import ast
import re
import shutil
import subprocess
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIPPED = ("node_modules", "/vendor/", "/test/", "/tests/")

# Timers firing more often than daily: file -> why no event can replace it
FREQUENT_TIMERS = {
    "config/app/Headscale/x86-64-setup-headscale-ddns.timer":
        "the home's public IP changes on the router: no event reaches this machine",
    "config/setup/persist_snapshot/x86-64-setup-persist-snapshot.timer":
        "hourly snapshots of /persist: a backup, not a check",
}

# Sleeping loops: (file, the sleep's argument) -> what makes it no permanent poller
SLEEPING_LOOPS = {
    ("config/service/forwarded_port/forwarded_port.py", "INTERVAL"):
        "Proton VPN's port is leased for 60 s (NAT-PMP): renewed, or it closes",
    ("config/app/adb Tunnel/adb_tunnel.py", "self.keepalive_s"):
        "a keep-alive: the phone's app drops a standby silent for three of them",
    ("config/app/Digital Play Interface/play/steam_catchup.py", "SETTLE_S"):
        "a pause after an event, for its burst to settle",
    ("config/app/Proton Drive/system/proton_drive_ready.py", "SETTLE_S"):
        "a pause after the socket's folder changed, for the daemon to listen",
    ("config/app/LLM Serve/llm.py", "2"): "a start waiting for the model server, with a deadline",
    ("config/app/LLM Serve/split_engine.py", "0.5"): "a start waiting for the other machine's port, with a deadline",
    ("config/app/Syncthing/syncthing_configure.py", "1"): "a start waiting for Syncthing, with a deadline",
    ("config/app/KWallet/initialize.py", "0.05"): "a start waiting for ksecretd's socket, with a deadline",
    ("config/app/Digital Play Interface/library/fetch/utils.py", "1"):
        "a fetch by hand waiting for a Cloudflare check to be solved, with a deadline",
    ("config/app/Clipboard Sync/clipboard_sync_hub.py", "5"): "a retry while the hub can't be reached",
    ("config/app/Digital Play Interface/save/retroarch_watch.py", "RETRY_S"): "a retry while Syncthing doesn't answer",
    ("config/app/lib/sandbox.sh", "1"): "a start waiting for Proton Drive to be ready, with a deadline",
}


def sources(*patterns: str) -> list[Path]:
    found = []
    for pattern in patterns:
        for path in ROOT.rglob(pattern):
            rel = "/" + path.relative_to(ROOT).as_posix()
            if path.is_file() and not rel.startswith(("/private/", "/.", "/test/")) and not any(s in rel for s in SKIPPED):
                found.append(path)
    return sorted(set(found))


def python_sleeping_loops(text: str) -> list[tuple[int, str]]:
    """(line, argument) of each sleep inside a `while True` loop."""
    found = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value in (True, 1):
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and call.args
                        and getattr(call.func, "attr", getattr(call.func, "id", None)) == "sleep"):
                    found.append((call.lineno, ast.unparse(call.args[0])))
    return found


def shell_sleeping_loops(text: str) -> list[tuple[int, str]]:
    """(line, argument) of each sleep inside a `while true`/`while :` loop."""
    found = []
    for loop in re.finditer(r"\bwhile\s+(?:true|:)\s*;?\s*(?:do\b)?(.*?)\bdone\b", text, re.S):
        for sleep in re.finditer(r"\bsleep\s+([^\s;)]+)", loop.group(1)):
            found.append((text.count("\n", 0, loop.start(1) + sleep.start()) + 1, sleep.group(1)))
    return found


def is_shell(path: Path) -> bool:
    if path.suffix == ".sh":
        return True
    if path.suffix:
        return False
    try:
        return path.read_bytes()[:20].startswith((b"#!/bin/bash", b"#!/bin/sh", b"#!/usr/bin/env bash"))
    except OSError:
        return False


def seconds_between_firings(calendar: str) -> float:
    """What systemd says of an OnCalendar= value: the time between its next two firings."""
    out = subprocess.run(["systemd-analyze", "calendar", "--iterations=2", calendar],
                         capture_output=True, text=True, check=True).stdout
    times = re.findall(r"\(in UTC\): \w{3} (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", out)
    first, second = (datetime.strptime(t, "%Y-%m-%d %H:%M:%S") for t in times[:2])
    return (second - first).total_seconds()


def span_seconds(value: str) -> float:
    """A systemd time span ("5min", "1h 30s", "7d", "90") in seconds."""
    units = {"us": 1e-6, "ms": 1e-3, "s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600,
             "d": 86400, "day": 86400, "w": 604800, "week": 604800, "month": 2629800, "y": 31557600, "year": 31557600}
    total = 0.0
    for number, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]*)", value.strip().lower()):
        total += float(number) * units.get(unit.rstrip("s") if unit not in units else unit, 1)
    return total


class NoPermanentPollerTests(unittest.TestCase):
    def test_no_timer_fires_more_often_than_daily_but_those_listed(self):
        frequent = {}
        for timer in sources("*.timer"):
            rel = timer.relative_to(ROOT).as_posix()
            for key, value in re.findall(r"^(On\w+)=(.+)$", timer.read_text(), re.M):
                if key in ("OnUnitActiveSec", "OnUnitInactiveSec") and span_seconds(value) < 86400:
                    frequent[rel] = f"{key}={value}"
                elif key == "OnCalendar" and shutil.which("systemd-analyze") and seconds_between_firings(value) < 86400:
                    frequent[rel] = f"{key}={value}"
        unlisted = {rel: why for rel, why in frequent.items() if rel not in FREQUENT_TIMERS}
        self.assertEqual(unlisted, {}, "a timer more often than daily: wait for the event that says something changed "
                                       "(AGENTS.md, rule 14), or list it in FREQUENT_TIMERS with why none exists")
        self.assertEqual(sorted(set(FREQUENT_TIMERS) - set(frequent)), [], "listed, but no longer frequent: unlist it")

    def test_no_loop_sleeps_forever_but_those_listed(self):
        found = {}
        for path in sources("*.py", "*"):
            rel = path.relative_to(ROOT).as_posix()
            if path.suffix == ".py":
                loops = python_sleeping_loops(path.read_text(encoding="utf-8", errors="replace"))
            elif is_shell(path):
                loops = shell_sleeping_loops(path.read_text(encoding="utf-8", errors="replace"))
            else:
                continue
            for line, argument in loops:
                found.setdefault((rel, argument), line)
        unlisted = [f"{rel}:{line} sleep({argument})" for (rel, argument), line in sorted(found.items())
                    if (rel, argument) not in SLEEPING_LOOPS]
        self.assertEqual(unlisted, [], "a loop that sleeps: wait for the event instead (AGENTS.md, rule 14); if it is "
                                       "temporary (a deadline, a settle, a retry until a service is back), list it "
                                       "in SLEEPING_LOOPS with what ends it")
        self.assertEqual(sorted(set(SLEEPING_LOOPS) - set(found)), [], "listed, but no longer there: unlist it")

    def test_the_finders_find_what_they_look_for(self):
        self.assertEqual(python_sleeping_loops("import time\nwhile True:\n    work()\n    time.sleep(INTERVAL)\n"),
                         [(4, "INTERVAL")])
        self.assertEqual(python_sleeping_loops("while not ready():\n    time.sleep(1)\n"), [])  # Ends by itself
        self.assertEqual(shell_sleeping_loops("while :; do\n  check\n  sleep 30\ndone\n"), [(3, "30")])
        self.assertEqual(shell_sleeping_loops("for i in 1 2; do sleep 1; done\n"), [])
        self.assertEqual(span_seconds("5min"), 300)
        self.assertEqual(span_seconds("7d"), 7 * 86400)
        self.assertEqual(span_seconds("1h 30s"), 3630)
        if shutil.which("systemd-analyze"):
            self.assertEqual(seconds_between_firings("hourly"), 3600)
            self.assertEqual(seconds_between_firings("*-*-* 02:30"), 86400)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python
"""What is still missing or broken on this machine, after an install or a rebuild.

Installed as x86-64-setup-check on every host. Run it as the user:

    x86-64-setup-check           # a checklist grouped by area
    x86-64-setup-check --json    # the same, for a program

Each line is ✓ (fine), ✗ (a problem: what to do follows it) or – (not
applicable here, or it can't tell: a service that needs root to look at, a
phone that is off). The exit status is 1 when a line is ✗.

It only looks, never changes anything: no service is started, no file is
written, nothing is signed in to. Each check is small, independent and has a
time limit, so one that hangs (a network that doesn't answer) is reported as
such and the others still run.

What this machine should have comes from the build: /etc/x86-64-setup/
post-install-check (build/ng_install_post_install_check.py: the host, its
cable link, the private/secrets/ files its build reads, whether it is the hub that
runs Headscale, Jellyfin, Syncthing, Clipboard Sync's and Pi Remote's hubs),
/etc/x86-64-setup/machine-state (the state kept through a reinstall),
/usr/local/bin/mount-persisting-dirs.sh (the persisted folders), the unit
files the build enabled, and ~/.ssh/config (the machines' tailnet addresses).
"""

import argparse
import datetime
import importlib.machinery
import importlib.util
import json
import os
import pwd
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

CONFIG = Path("/etc/x86-64-setup/post-install-check")
MACHINE_STATE = Path("/etc/x86-64-setup/machine-state")
MACHINE_STATE_MARKS = Path("/var/lib/x86-64-setup-machine-state")
MOUNT_SCRIPT = Path("/usr/local/bin/mount-persisting-dirs.sh")
MOUNTINFO = Path("/proc/self/mountinfo")
CMDLINE = Path("/proc/cmdline")
BUILD_LOGS = Path("/var/log/boot/arch-setup")
BACKUP_STATE = Path("/var/lib/x86-64-setup-backup")
BACKUP_OUTGOING = Path("/var/tmp/x86-64-setup-backup")
DDNS_SCRIPT = Path("/usr/local/bin/x86-64-setup-headscale-ddns")
HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)  # Not $HOME: the user's real one
PROTON_DRIVE = HOME  # Proton Drive's folder: the home (its consume, exist, produce)
SELECTION = HOME / "app/Proton Drive/selection"
SSH_CONFIG = HOME / ".ssh/config"
SSH_KEY = HOME / ".ssh/id_ed25519"
CLIPBOARD_DEVICES = HOME / "app/Clipboard Sync/devices"
PI_REMOTE_DEVICES = HOME / "app/Pi/remote-devices"
SYNCTHING_CONFIG = HOME / "app/Syncthing/config.xml"
SYNCTHING_API = "http://127.0.0.1:8384"
JELLYFIN = "http://127.0.0.1:8096"
JELLYFIN_DB = HOME / "app/Jellyfin/.local/share/jellyfin/data/jellyfin.db"
JELLYFIN_USERS = ("admin", "max")
HEADSCALE_PORT = 8443
CERT_DAYS_WARN = 20
BACKUP_MAX_AGE_H = 48
SYNCTHING_SEEN_DAYS = 7
DEFAULT_TIMEOUT_S = 20

OK, PROBLEM, UNKNOWN = "ok", "problem", "unknown"
SYMBOLS = {OK: "✓", PROBLEM: "✗", UNKNOWN: "–"}
RECIPES = "doc/RECIPES.md"


@dataclass
class Result:
    name: str
    status: str
    detail: str
    fix: str = ""


def ok(name: str, detail: str) -> Result:
    return Result(name, OK, detail)


def problem(name: str, detail: str, fix: str = "") -> Result:
    return Result(name, PROBLEM, detail, fix)


def unknown(name: str, detail: str) -> Result:
    return Result(name, UNKNOWN, detail)


# Helpers: commands, systemd, files

def run(*args: str, timeout: float = 15) -> subprocess.CompletedProcess:
    """A command's output; never raises for its exit status."""
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def systemctl(*args: str, user: bool = False, timeout: float = 15) -> subprocess.CompletedProcess:
    return run("systemctl", *(["--user"] if user else []), *args, timeout=timeout)


def show(unit: str, *props: str, user: bool = False) -> dict[str, str]:
    """A unit's properties (timestamps in seconds since the epoch)."""
    result = systemctl(
        "show", unit, "--timestamp=unix", *(f"--property={p}" for p in props), user=user
    )
    return parse_properties(result.stdout)


def parse_properties(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key:
            values[key] = value
    return values


def unix_time(value: str) -> float | None:
    """systemctl's --timestamp=unix value ("@1796250000"), or None when empty."""
    value = value.strip().lstrip("@")
    try:
        return float(value) if value and value != "0" else None
    except ValueError:
        return None


def unit_state(unit: str, user: bool = False) -> Result:
    """✓ when the unit is active, ✗ otherwise, with how to see why."""
    scope = "--user " if user else ""
    props = show(unit, "LoadState", "ActiveState", "SubState", "Result", user=user)
    if props.get("LoadState") == "not-found":
        return problem(unit, "not installed", f"rebuild: sudo python build.py update ({RECIPES}, \"Apply a change\")")
    state = props.get("ActiveState", "unknown")
    if state in ("active", "reloading"):
        return ok(unit, f"{state} ({props.get('SubState', '')})")
    return problem(
        unit,
        f"{state} ({props.get('Result', '')})",
        f"journalctl {scope}-b -u {unit}; systemctl {scope}restart {unit}",
    )


def readable_text(path: Path) -> str | None:
    """The file's text; None when it is missing. PermissionError goes up."""
    try:
        return path.read_text(errors="replace")
    except FileNotFoundError:
        return None


def exists(path: Path) -> bool | None:
    """Whether it exists; None when a folder on the way can't be read."""
    try:
        path.stat()
        return True
    except FileNotFoundError:
        return False
    except PermissionError:
        return None


def age(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 2 * 86400:
        return f"{seconds / 3600:.0f} h ago"
    return f"{seconds / 86400:.0f} days ago"


def load_config(path: Path = CONFIG) -> dict:
    """The build's description of this machine (build/ng_install_post_install_check.py)."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def ssh_addresses(text: str) -> dict[str, str]:
    """Host -> HostName of ~/.ssh/config's one-name Host blocks."""
    addresses, current = {}, None
    for line in text.splitlines():
        words = line.split()
        if len(words) < 2:
            continue
        key = words[0].lower()
        if key == "host":
            current = words[1] if len(words) == 2 else None
        elif key == "hostname" and current:
            addresses[current] = words[1]
    return addresses


def persisted_dirs(script: str) -> list[str]:
    """The CURRENT_DIRS=( "..." ) array of mount-persisting-dirs.sh."""
    match = re.search(r"^CURRENT_DIRS=\((.*?)^\)", script, re.S | re.M)
    if not match:
        return []
    return [path.rstrip("/") for path in re.findall(r'"([^"]+)"', match.group(1))]


def mount_points(mountinfo: str) -> set[str]:
    """Mount points of /proc/self/mountinfo (octal escapes such as \\040 undone)."""
    points = set()
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) > 4:
            points.add(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4]))
    return points


# System

def check_failed_units(config: dict) -> list[Result]:
    results = []
    for user in (False, True):
        scope = "user" if user else "system"
        listing = systemctl("list-units", "--state=failed", "--plain", "--no-legend", "--full", user=user)
        if listing.returncode != 0:
            results.append(unknown(f"failed {scope} units", listing.stderr.strip() or "systemctl failed"))
            continue
        failed = failed_units(listing.stdout)
        if failed:
            flag = "--user " if user else ""
            results.append(problem(
                f"failed {scope} units", ", ".join(failed),
                f"journalctl {flag}-b -u <unit>; once fixed: systemctl {flag}reset-failed",
            ))
        else:
            results.append(ok(f"failed {scope} units", "none"))
    return results


def failed_units(text: str) -> list[str]:
    return [line.split()[0].lstrip("●").strip() or line.split()[1] for line in text.splitlines() if line.strip()]


def check_build(config: dict) -> list[Result]:
    """The last build's outcome, its warnings about missing files, and whether it is booted."""
    try:
        logs = sorted(BUILD_LOGS.glob("x86-64-setup-*.log"), key=build_log_time)
    except PermissionError:
        return [unknown("last build", f"needs root: {BUILD_LOGS}")]
    if not logs:
        return [unknown("last build", f"no log in {BUILD_LOGS}")]
    latest = logs[-1]
    try:
        text = latest.read_text(errors="replace")
    except PermissionError:
        return [unknown("last build", f"needs root: sudo less {latest}")]
    finished = latest.stat().st_mtime
    outcome = build_outcome(text)
    when = datetime.datetime.fromtimestamp(finished).strftime("%Y-%m-%d %H:%M")
    results = []
    if outcome == "complete":
        results.append(ok("last build", f"succeeded, {when}"))
    elif outcome:
        results.append(problem(
            "last build", f"stopped, {when}: {outcome}",
            f"the command that failed is in {latest}; fix it, then sudo python build.py update",
        ))
    else:
        results.append(problem(
            "last build", f"unfinished ({when}): still running, or killed",
            f"read the end of {latest}; then sudo python build.py update",
        ))
    missing = build_warnings(text)
    if missing:
        results.append(problem(
            "build warnings", "; ".join(missing[:3]) + (f" (+{len(missing) - 3})" if len(missing) > 3 else ""),
            "put the file in private/secrets/ (synced by Proton Drive), then sudo python build.py update",
        ))
    results.append(check_booted_image(outcome == "complete", finished))
    return results


def build_log_time(path: Path) -> str:
    """x86-64-setup-update-20261202-165455-36010.log sorts by its date and time."""
    match = re.search(r"-(\d{8}-\d{6})-", path.name)
    return match.group(1) if match else ""


def build_outcome(text: str) -> str | None:
    """"complete", the reason the build stopped, or None (no end written)."""
    if "build complete" in text:
        return "complete"
    match = re.search(r"Build stopped: (.*)", text)
    return match.group(1).strip()[:200] if match else None


def build_warnings(text: str) -> list[str]:
    """A step's warnings that something it needs is missing (private/secrets/ files, mostly)."""
    found = []
    for line in text.splitlines():
        # build.<step> since 2026-12-09, step.<step> in the logs of builds before
        match = re.search(r" WARNING (?:build|step)\.\w+: (.*missing.*)", line)
        if match and match.group(1) not in found:
            found.append(match.group(1)[:160])
    return found


def boot_time() -> float:
    for line in Path("/proc/stat").read_text().splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    return time.time() - time.monotonic()


def check_booted_image(built: bool, finished: float) -> Result:
    if "impermanence_source=@clean.previous" in CMDLINE.read_text():
        return problem(
            "running image", "the previous build (boot menu's \"Arch (previous build)\")",
            "sudo x86-64-setup-failed-boot shows why the new one failed (doc/BOOT_SAFETY.md)",
        )
    if built and finished > boot_time():
        return problem("running image", "a newer image was built after this boot", "reboot to use it")
    return ok("running image", "the newest build")


def check_persisted(config: dict) -> Result:
    try:
        expected = persisted_dirs(MOUNT_SCRIPT.read_text())
    except OSError as error:
        return problem("persisted folders", f"can't read {MOUNT_SCRIPT}: {error}", "rebuild")
    if not expected:
        return unknown("persisted folders", f"no list in {MOUNT_SCRIPT}")
    mounted = mount_points(MOUNTINFO.read_text())
    missing = [path for path in expected if path not in mounted]
    if missing:
        return problem(
            "persisted folders", f"not mounted: {', '.join(missing)}",
            "journalctl -b -u mount-persisting-dirs.service (whatever is written there is lost at the next boot)",
        )
    return ok("persisted folders", f"all {len(expected)} mounted from /persist")


def check_timers(config: dict) -> list[Result]:
    """Every x86-64-setup timer the build enabled is waiting for its next run."""
    results = []
    for user in (False, True):
        listing = systemctl(
            "list-unit-files", "--no-legend", "--plain", "--state=enabled", "x86-64-setup-*.timer", user=user
        )
        timers = [line.split()[0] for line in listing.stdout.splitlines() if line.strip()]
        inactive = []
        for timer in timers:
            if systemctl("is-active", timer, user=user).stdout.strip() != "active":
                inactive.append(timer)
        scope = "user" if user else "system"
        if inactive:
            flag = "--user " if user else ""
            results.append(problem(f"{scope} timers", f"not active: {', '.join(inactive)}", f"systemctl {flag}start <timer>"))
        elif timers:
            results.append(ok(f"{scope} timers", f"{len(timers)} active"))
        else:
            results.append(unknown(f"{scope} timers", "none enabled"))
    return results


# Repository

def checkout(config: dict) -> Path:
    return Path(config.get("checkout", str(PROTON_DRIVE / "produce/x86-64_setup")))


def check_checkout_git(config: dict) -> Result:
    folder = checkout(config)
    if not folder.is_dir():
        return problem("checkout", f"{folder} is not here", "Proton Drive brings it once signed in (see Proton Drive below)")
    if not (folder / ".git").is_dir():
        return problem(
            "checkout .git", f"{folder} has no .git",
            "systemctl --user start x86-64-setup-git-checkouts (doc/RECIPES.md, \"Get a git checkout's .git back\")",
        )
    head = run("git", "-C", str(folder), "log", "-1", "--format=%h %cr", timeout=10)
    return ok("checkout .git", head.stdout.strip() or "present")


def check_secrets(config: dict) -> Result:
    secrets = checkout(config) / "private/secrets"
    if not secrets.is_dir():
        return problem("private/secrets/", f"{secrets} is not here", "Proton Drive syncs it with the checkout; builds need it")
    needed = config.get("secrets", [])
    if not needed:
        return unknown("private/secrets/", f"present; which files this build needs is unknown ({CONFIG} missing: rebuild)")
    missing = [name for name in needed if not (checkout(config) / name).exists()]
    if missing:
        return problem(
            "private/secrets/", f"missing: {', '.join(missing)}",
            "copy them from another machine's checkout (they are synced by Proton Drive), then rebuild",
        )
    return ok("private/secrets/", f"all {len(needed)} files the build reads")


# Machine state

def check_machine_state(config: dict) -> list[Result]:
    try:
        listing = json.loads(MACHINE_STATE.read_text())
    except (OSError, ValueError):
        return [problem("machine state", f"{MACHINE_STATE} missing", "rebuild")]
    results = [unit_result("restore at boot", "x86-64-setup-machine-state-restore.service")]
    store = Path(listing["secrets"]) / "state" / listing["host"]
    unmarked = []
    for item in listing["items"]:
        mark = MACHINE_STATE_MARKS / (item.strip("/").replace("/", "#") + ".mark")
        how = (readable_text(mark) or "").strip()
        here = exists(Path(item))
        if how:
            if here is False:
                kept = store / item.strip("/")
                fix = (
                    f"sudo rm '{mark}' and reboot: it is put back from {kept}" if exists(kept)
                    else "nothing kept in private/secrets/state/ either: make it again (its feature's doc)"
                )
                results.append(problem(item, f"{how}, but the file is gone", fix))
            else:
                results.append(ok(item, how + ("" if here else " (needs root to see the file)")))
        else:
            unmarked.append(item)
            kept = exists(store / item.strip("/"))
            detail = "not restored yet: private/secrets/ has it, the next boot puts it back" if kept else "not marked"
            results.append(problem(item, detail, "reboot (x86-64-setup-machine-state-restore runs at boot)"))
    results.append(machine_state_persisted())
    # Saved when a file changes (a path unit), never on a schedule: an old save only means nothing changed
    watch = show("x86-64-setup-machine-state-save.path", "ActiveState")
    if watch.get("ActiveState") != "active":
        results.append(problem("save on change", "not watching", "sudo systemctl start x86-64-setup-machine-state-save.path"))
    else:
        results.append(ok("save on change", "watching"))
    save = show("x86-64-setup-machine-state-save.service", "Result", "ExecMainExitTimestamp")
    last = unix_time(save.get("ExecMainExitTimestamp", ""))
    if last is None:
        results.append(ok("last save", "none since boot: nothing changed"))
    elif save.get("Result") != "success":
        results.append(problem("last save", f"failed {age(time.time() - last)}", "journalctl -u x86-64-setup-machine-state-save"))
    else:
        results.append(ok("last save", age(time.time() - last)))
    return results


def machine_state_persisted() -> Result:
    try:
        persisted = persisted_dirs(MOUNT_SCRIPT.read_text())
    except OSError:
        return unknown("restore marks persisted", f"can't read {MOUNT_SCRIPT}")
    marks = str(MACHINE_STATE_MARKS)
    if any(marks == path or marks.startswith(path + "/") for path in persisted):
        return ok("restore marks persisted", marks)
    return problem(
        "restore marks persisted", f"{marks} is not in persisting_dirs: each boot restores every item again",
        f"add \"{marks}\" to persisting_dirs in config/base.toml and rebuild",
    )


def unit_result(name: str, unit: str, user: bool = False) -> Result:
    """How a one-shot unit's last run since boot ended."""
    props = show(unit, "LoadState", "ActiveState", "Result", "ExecMainExitTimestamp", user=user)
    return run_result(name, unit, props, user, time.time())


def run_result(name: str, unit: str, props: dict[str, str], user: bool, now: float) -> Result:
    if props.get("LoadState") == "not-found":
        return problem(name, f"{unit} not installed", f"rebuild ({RECIPES}, \"Apply a change\")")
    if props.get("Result", "success") != "success" or props.get("ActiveState") == "failed":
        flag = "--user " if user else ""
        return problem(name, f"{unit}: {props.get('Result')}", f"journalctl {flag}-b -u {unit}")
    last = unix_time(props.get("ExecMainExitTimestamp", ""))
    if props.get("ActiveState") in ("activating", "deactivating"):
        return unknown(name, f"{unit} running now")
    if last is None:
        return unknown(name, f"{unit} not run since boot")
    return ok(name, f"{unit} succeeded {age(now - last)}")


# Proton Drive

def check_proton_drive(config: dict) -> list[Result]:
    results = []
    try:
        status_run = run("proton_drive", "status", "--json", timeout=15)
        status = json.loads(status_run.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        status = None
        results.append(problem("client", f"no status: {error}", "systemctl --user status proton_drive"))
    if status is not None:
        results.extend(proton_drive_status(status))
    results.append(unit_state("x86-64-setup-proton-drive-ready.service", user=True))
    if SELECTION.is_file() and SELECTION.read_text().strip():
        lines = len(SELECTION.read_text().split())
        results.append(ok("selection list", f"{SELECTION} ({lines} paths)"))
    else:
        results.append(problem(
            "selection list", f"{SELECTION} missing or empty",
            "made from the configuration once signed in: systemctl --user restart x86-64-setup-proton-drive-ready",
        ))
    return results


def proton_drive_status(status: dict) -> list[Result]:
    if not status.get("loggedIn"):
        return [problem("signed in", "no", "open Proton Drive from the menu and sign in")]
    results = [ok("signed in", status.get("account", {}).get("email", "yes"))]
    settings = status.get("settings", {})
    state = status.get("state", "?")
    if status.get("lastError") or state == "error":
        results.append(problem("sync", f"{state}: {status.get('lastError')}", "proton_drive status; journalctl --user -u proton_drive"))
    elif settings.get("paused"):
        results.append(problem("sync", "paused", "resume it from the Proton Drive tray icon"))
    else:
        last = status.get("lastSyncAt")
        when = f", last sync {age(time.time() - last / 1000)}" if last else ""
        results.append(ok("sync", f"{state}{when}"))
    stats = status.get("stats", {})
    conflicts, errors = stats.get("unresolvedConflicts", 0), stats.get("errorItems", 0)
    if conflicts or errors:
        results.append(problem(
            "conflicts", f"{conflicts} unresolved conflicts, {errors} items in error",
            "open Proton Drive from the menu: its window lists them",
        ))
    else:
        results.append(ok("conflicts", "none"))
    for key in ("filesMissing", "accountMismatch", "diskFull"):
        if status.get(key):
            results.append(problem(key, str(status[key])[:160], "open Proton Drive from the menu"))
    return results


# Tailscale

def check_tailscale(config: dict) -> list[Result]:
    try:
        status = json.loads(run("tailscale", "status", "--json", timeout=10).stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return [problem("tailscaled", f"no status: {error}", "systemctl status tailscaled")]
    try:
        addresses = ssh_addresses(SSH_CONFIG.read_text())
    except OSError:
        addresses = {}
    return tailscale_results(status, host(config), config.get("hosts", []), addresses)


def tailscale_results(status: dict, me: str, hosts: list[str], addresses: dict[str, str]) -> list[Result]:
    state = status.get("BackendState")
    if state != "Running":
        fix = "sudo tailscale up --login-server https://headscale.maximilien.leclei.net:8443" if state == "NeedsLogin" else "systemctl status tailscaled"
        return [problem("state", str(state), fix)]
    own = status.get("Self", {}).get("TailscaleIPs", [])
    expected = addresses.get(me)
    results = []
    if expected is None:
        results.append(unknown("address", f"{', '.join(own)} ({me} not in ~/.ssh/config)"))
    elif expected in own:
        results.append(ok("address", expected))
    else:
        results.append(problem(
            "address", f"{', '.join(own) or 'none'}, expected {expected} (~/.ssh/config)",
            "its node (/var/lib/tailscale/tailscaled.state) is a new one: see Machine state, or give it "
            f"{expected} again on the desktop: sudo headscale nodes list",
        ))
    peers = {ip: peer for peer in status.get("Peer", {}).values() for ip in peer.get("TailscaleIPs", [])}
    for other in hosts:
        if other == me or other not in addresses:
            continue
        peer = peers.get(addresses[other])
        if peer is None:
            results.append(problem(f"peer {other}", f"{addresses[other]} is not on the tailnet", "on the desktop: sudo headscale nodes list"))
        elif peer.get("Online"):
            results.append(ok(f"peer {other}", f"{addresses[other]} online"))
        else:
            results.append(unknown(f"peer {other}", f"{addresses[other]} offline (switched off?)"))
    return results


def host(config: dict) -> str:
    return config.get("host") or socket.gethostname()


# Git checkouts in Proton Drive

def check_git_checkouts(config: dict) -> list[Result]:
    records = checkout(config) / "private/secrets/git_remotes"
    if show("x86-64-setup-git-checkouts.service", "LoadState", user=True).get("LoadState") == "not-found":
        return [problem("x86-64-setup-git-checkouts", "not installed", f"rebuild ({RECIPES}, \"Apply a change\")")]
    if not records.is_dir():
        return [problem(
            "records", f"{records} missing: no machine recorded its checkouts yet",
            "systemctl --user start x86-64-setup-git-checkouts (doc/RECIPES.md, \"Get a git checkout's .git back\")",
        )]
    recorded = set()
    for file in sorted(records.glob("*.json")):
        try:
            recorded.update(json.loads(file.read_text()))
        except (OSError, ValueError):
            continue
    without = git_checkouts_without_git(PROTON_DRIVE, recorded)
    if without:
        return [problem(
            "checkouts", f"without .git: {', '.join(without)}",
            "systemctl --user start x86-64-setup-git-checkouts; journalctl --user -u x86-64-setup-git-checkouts",
        )]
    here = sum(1 for path in recorded if (PROTON_DRIVE / path).is_dir())
    return [ok("checkouts", f"all {here} here have their .git ({len(recorded)} recorded)")]


def git_checkouts_without_git(folder: Path, recorded: set[str]) -> list[str]:
    """Recorded checkouts whose folder is here without a .git."""
    return sorted(
        path for path in recorded
        if (folder / path).is_dir() and not (folder / path / ".git").exists()
    )


# Backups

def check_backup(config: dict) -> list[Result]:
    results = []
    alert = readable_text(BACKUP_STATE / "alert") if BACKUP_STATE.is_dir() else None
    if alert:
        results.append(problem("alert", alert.strip()[:200], f"{RECIPES}, \"Back up and restore /persist\""))
    try:
        uploaded = readable_text(BACKUP_STATE / "uploaded") or ""
    except PermissionError:
        return [unknown("last backup", f"needs root: {BACKUP_STATE}")]
    results.append(last_backup(uploaded, time.time()))
    try:
        pending = sorted(p.name for p in BACKUP_OUTGOING.glob("*.tar.zst"))
    except PermissionError:
        pending = []
    if pending:
        results.append(unknown("waiting to be sent", ", ".join(pending)))
    results.append(unit_result("last pack", "x86-64-setup-backup-pack.service"))
    results.append(unit_result("last upload", "x86-64-setup-backup-upload.service", user=True))
    return results


def last_backup(uploaded: str, now: float) -> Result:
    """The newest archive sent (its name holds when it was packed)."""
    times = []
    for name in uploaded.split():
        match = re.search(r"-(\d{4}-\d{2}-\d{2}_\d{4})-(full|incr)\.tar\.zst$", name)
        if match:
            times.append(datetime.datetime.strptime(match.group(1), "%Y-%m-%d_%H%M").timestamp())
    fix = (
        "it runs at night (02:30 pack, 03:00 send); now: sudo systemctl start "
        "x86-64-setup-backup-pack && systemctl --user start x86-64-setup-backup-upload"
    )
    if not times:
        return problem("last backup", "none sent from this machine yet", fix)
    newest = max(times)
    if now - newest > BACKUP_MAX_AGE_H * 3600:
        return problem("last backup", f"packed {age(now - newest)}", fix)
    return ok("last backup", f"packed {age(now - newest)}")


# SSH

def check_ssh(config: dict) -> list[Result]:
    if not SSH_KEY.is_file():
        return [problem("key", f"{SSH_KEY} missing", "see Machine state: it is restored from private/secrets/state/ at boot")]
    results = [ok("key", str(SSH_KEY))]
    try:
        answer = run(
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=yes", "git@codeberg.org", timeout=15,
        )
        results.append(codeberg_result(answer.stdout + answer.stderr))
    except subprocess.TimeoutExpired:
        results.append(unknown("Codeberg", "no answer in 15 s"))
    return results


def codeberg_result(output: str) -> Result:
    if "successfully authenticated" in output:
        return ok("Codeberg", "accepts the key")
    if "Host key verification failed" in output or "No ED25519 host key" in output:
        return unknown("Codeberg", "codeberg.org's host key is not in ~/.ssh/known_hosts yet (the first git fetch adds it)")
    if "Permission denied" in output:
        return problem("Codeberg", "refuses the key", f"add {SSH_KEY}.pub at https://codeberg.org/user/settings/keys")
    return unknown("Codeberg", output.strip().splitlines()[-1][:160] if output.strip() else "no answer")


# Cable link

def check_cable_link(config: dict) -> list[Result]:
    link = config.get("llm_direct_link")
    interface, address = link["interface"], link["address"].split("/")[0]
    connections = run("nmcli", "-t", "-f", "NAME,DEVICE", "connection", "show", "--active", timeout=10).stdout
    known = run("nmcli", "-t", "-f", "NAME", "connection", "show", timeout=10).stdout.split()
    if "llm-direct" not in known:
        return [problem("llm-direct", "no such NetworkManager connection", "rebuild (step j writes it)")]
    carrier = (readable_text(Path(f"/sys/class/net/{interface}/carrier")) or "").strip()
    if carrier != "1":
        return [unknown("llm-direct", f"{interface}: no cable plugged in")]
    if f"llm-direct:{interface}" not in connections.splitlines():
        return [problem("llm-direct", f"not active on {interface}", "nmcli connection up llm-direct")]
    if address not in run("ip", "-4", "-o", "addr", "show", "dev", interface, timeout=10).stdout:
        return [problem("llm-direct", f"{interface} lacks {address}", "nmcli connection up llm-direct")]
    return [ok("llm-direct", f"{interface} up, {address}")]


# The hub (desktop): Headscale, Jellyfin, Syncthing, Clipboard Sync, Pi Remote, media ranking

def ddns_module():
    """config/app/Headscale/headscale_ddns.py as installed: its names, ports and helpers."""
    loader = importlib.machinery.SourceFileLoader("headscale_ddns", str(DDNS_SCRIPT))
    spec = importlib.util.spec_from_loader("headscale_ddns", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def check_headscale(config: dict) -> list[Result]:
    results = [unit_state("x86-64-setup-headscale.service")]
    ddns = ddns_module()
    name = f"{ddns.SUBDOMAINS[0]}.{ddns.DOMAIN}"
    results.append(certificate_days(name))
    try:
        interface = ddns.router_interface()
        igd = upnp_gateway(interface)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as error:
        return results + [unknown("router", f"no UPnP gateway: {error}")]
    lan_ip = ddns.local_ip(interface)
    external = upnp_external_ip(igd)
    for subdomain in ddns.SUBDOMAINS:
        results.append(dns_result(f"{subdomain}.{ddns.DOMAIN}", external))
    missing = []
    for port, purpose in ddns.PORTS.items():
        client = upnp_mapping(igd, port)
        if client != lan_ip:
            missing.append(f"{port} ({purpose}{': to ' + client if client else ''})")
    if missing:
        results.append(problem(
            "router ports", f"not forwarded to {lan_ip}: {', '.join(missing)}",
            "sudo systemctl start x86-64-setup-headscale-ddns; journalctl -u x86-64-setup-headscale-ddns",
        ))
    else:
        results.append(ok("router ports", f"{', '.join(ddns.PORTS)} forwarded to {lan_ip}"))
    return results


def certificate_days(name: str) -> Result:
    """The certificate Headscale serves, checked as a client would."""
    context = ssl.create_default_context()
    try:
        with socket.create_connection(("127.0.0.1", HEADSCALE_PORT), timeout=10) as raw:
            with context.wrap_socket(raw, server_hostname=name) as tls:
                not_after = tls.getpeercert()["notAfter"]
    except (OSError, ssl.SSLError) as error:
        return problem("certificate", f"{name}: {error}", "sudo systemctl start x86-64-setup-headscale-cert; journalctl -u x86-64-setup-headscale-cert")
    days = (ssl.cert_time_to_seconds(not_after) - time.time()) / 86400
    return certificate_result(days)


def certificate_result(days: float) -> Result:
    if days < CERT_DAYS_WARN:
        return problem(
            "certificate", f"{days:.0f} days left (renewed from 30 days left)",
            "journalctl -u x86-64-setup-headscale-cert; sudo systemctl start x86-64-setup-headscale-cert",
        )
    return ok("certificate", f"{days:.0f} days left")


def dns_result(name: str, external: str | None) -> Result:
    try:
        found = sorted({info[4][0] for info in socket.getaddrinfo(name, None, socket.AF_INET)})
    except OSError as error:
        return problem(f"DNS {name}", str(error), "sudo systemctl start x86-64-setup-headscale-ddns")
    if external is None:
        return unknown(f"DNS {name}", f"{', '.join(found)} (the router didn't say the home's IP)")
    if found == [external]:
        return ok(f"DNS {name}", external)
    return problem(
        f"DNS {name}", f"{', '.join(found)}, the home is {external} (or the old one is still cached)",
        "sudo systemctl start x86-64-setup-headscale-ddns; journalctl -u x86-64-setup-headscale-ddns",
    )


def upnp_gateway(interface: str) -> str:
    """The router's UPnP control URL, as upnpc finds it."""
    output = run("upnpc", "-m", interface, "-s", timeout=20).stdout
    match = re.search(r"Found valid IGD : (\S+)", output)
    if not match:
        raise RuntimeError("upnpc found no gateway")
    return match.group(1)


def upnp_services(url: str) -> list[str]:
    ppp, ip = "urn:schemas-upnp-org:service:WANPPPConnection:1", "urn:schemas-upnp-org:service:WANIPConnection:1"
    return [ppp, ip] if "PPP" in url.upper() else [ip, ppp]


def soap(url: str, service: str, action: str, arguments: dict[str, str]) -> str:
    body = "".join(f"<{key}>{value}</{key}>" for key, value in arguments.items())
    envelope = (
        '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>'
    )
    request = urllib.request.Request(url, data=envelope.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"',
    })
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.read().decode(errors="replace")
    except urllib.error.HTTPError as error:  # A SOAP fault (no such mapping) is a 500
        return error.read().decode(errors="replace")


def soap_value(xml: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}>([^<]*)</{tag}>", xml)
    return match.group(1) if match else None


def upnp_mapping(url: str, port: str) -> str | None:
    """The LAN address the router forwards TCP `port` to, or None."""
    for service in upnp_services(url):
        answer = soap(url, service, "GetSpecificPortMappingEntry", {
            "NewRemoteHost": "", "NewExternalPort": port, "NewProtocol": "TCP",
        })
        client = soap_value(answer, "NewInternalClient")
        if client or "<errorCode>714</errorCode>" in answer:
            return client
    return None


def upnp_external_ip(url: str) -> str | None:
    for service in upnp_services(url):
        address = soap_value(soap(url, service, "GetExternalIPAddress", {}), "NewExternalIPAddress")
        if address:
            return address
    return None


def check_jellyfin(config: dict) -> list[Result]:
    results = [
        unit_state("jellyfin.service", user=True),
        unit_state("jellyfin-mirror.service", user=True),
        unit_state("x86-64-setup-jellyfin-proxy.service"),
    ]
    base = (readable_text(checkout(config) / "private/secrets/jellyfin_path") or "").strip()
    try:
        with urllib.request.urlopen(f"{JELLYFIN}/{base}/System/Info/Public" if base else f"{JELLYFIN}/System/Info/Public", timeout=10) as response:
            info = json.load(response)
        results.append(jellyfin_wizard(info))
    except (OSError, ValueError) as error:
        results.append(problem("answers", f"{JELLYFIN}: {error}", "systemctl --user status jellyfin"))
    results.append(jellyfin_users(JELLYFIN_DB))
    return results


def jellyfin_wizard(info: dict) -> Result:
    if info.get("StartupWizardCompleted"):
        return ok("set up", f"version {info.get('Version', '?')}, startup wizard completed")
    return problem(
        "set up", "its startup wizard is not completed: a fresh database",
        "machine state restores jellyfin.db at boot; otherwise its wizard at http://127.0.0.1:8096",
    )


def jellyfin_users(database: Path) -> Result:
    """Its users, read from its database (their list is hidden from the login screen)."""
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=5)
        try:
            names = {row[0] for row in connection.execute("SELECT Username FROM Users")}
        finally:
            connection.close()
    except sqlite3.Error as error:
        return unknown("users", f"can't read {database}: {error}")
    missing = [name for name in JELLYFIN_USERS if name not in names]
    if missing:
        return problem("users", f"missing: {', '.join(missing)}", "doc/ARCHITECTURE.md, Jellyfin: its users")
    return ok("users", ", ".join(JELLYFIN_USERS))


def check_syncthing(config: dict) -> list[Result]:
    results = [unit_state("x86-64-setup-syncthing.service", user=True)]
    try:
        key = ElementTree.parse(SYNCTHING_CONFIG).findtext("gui/apikey") or ""
        expected = json.loads((checkout(config) / "private/secrets/syncthing_devices.json").read_text())
    except (OSError, ValueError, ElementTree.ParseError) as error:
        return results + [problem("devices", f"can't read its key or devices: {error}", "systemctl --user start x86-64-setup-syncthing-configure")]

    def api(path: str):
        request = urllib.request.Request(f"{SYNCTHING_API}{path}", headers={"X-API-Key": key})
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    try:
        configured = {device["deviceID"] for device in api("/rest/config/devices")}
        connections = api("/rest/system/connections").get("connections", {})
        stats = api("/rest/stats/device")
    except (OSError, ValueError) as error:
        return results + [problem("devices", f"its API: {error}", "systemctl --user status x86-64-setup-syncthing")]
    results.extend(syncthing_devices(expected, configured, connections, stats, time.time()))
    return results


def syncthing_devices(expected: dict, configured: set, connections: dict, stats: dict, now: float) -> list[Result]:
    results = []
    for name, device in sorted(expected.items()):
        if device not in configured:
            results.append(problem(f"device {name}", "not configured", "systemctl --user start x86-64-setup-syncthing-configure"))
        elif connections.get(device, {}).get("connected"):
            results.append(ok(f"device {name}", "connected"))
        else:
            seen = stats.get(device, {}).get("lastSeen", "")
            try:
                seconds = now - datetime.datetime.fromisoformat(seen).timestamp()
            except ValueError:
                seconds = float("inf")
            if seconds < SYNCTHING_SEEN_DAYS * 86400:
                results.append(unknown(f"device {name}", f"not connected, last seen {age(seconds)}"))
            else:
                results.append(problem(
                    f"device {name}", f"not seen for {SYNCTHING_SEEN_DAYS}+ days",
                    "open Syncthing on that device; it dials the desktop (port 22000)",
                ))
    return results


def check_device_lists(config: dict) -> list[Result]:
    results = [unit_state("x86-64-setup-clipboard-sync.service", user=True)]
    results.append(device_list("Clipboard Sync devices", CLIPBOARD_DEVICES, '"config/app/Clipboard Sync/clipboard_sync_device_cert.sh"'))
    results.append(unit_state("x86-64-setup-pi-remote.service", user=True))
    results.append(device_list("Pi Remote devices", PI_REMOTE_DEVICES, "config/app/Pi/README.md"))
    return results


def device_list(name: str, path: Path, how: str) -> Result:
    text = readable_text(path)
    devices = [line for line in (text or "").split() if not line.startswith("#")]
    if devices:
        return ok(name, f"{len(devices)}: {', '.join(devices)}")
    return problem(
        name, f"{path} {'empty' if text is not None else 'missing'}: every device is refused",
        f"restored at boot from private/secrets/state/ (Machine state); otherwise add the devices ({how})",
    )


def check_media_ranking(config: dict) -> list[Result]:
    results = [unit_state("x86-64-setup-media-ranking.path", user=True)]
    props = show("x86-64-setup-media-ranking.service", "LoadState", "Result", "ExecMainExitTimestamp", user=True)
    last = unix_time(props.get("ExecMainExitTimestamp", ""))
    if props.get("LoadState") == "not-found":
        results.append(problem("last publish", "not installed", "rebuild"))
    elif props.get("Result") != "success":
        results.append(problem("last publish", f"failed: {props.get('Result')}", "journalctl --user -u x86-64-setup-media-ranking"))
    elif last is None:
        results.append(unknown("last publish", "not run since boot (it runs when Brave's bookmarks change)"))
    else:
        results.append(ok("last publish", f"succeeded {age(time.time() - last)}"))
    return results


def check_clipboard_client(config: dict) -> list[Result]:
    return [unit_state("x86-64-setup-clipboard-sync-client.service", user=True)]


# The checks, by area, and where they apply

@dataclass
class Check:
    area: str
    run: Callable[[dict], Result | list[Result]]
    applies: Callable[[dict], bool] = lambda config: True
    timeout: float = DEFAULT_TIMEOUT_S


def is_hub(config: dict) -> bool:
    return bool(config.get("hub"))


CHECKS = [
    Check("System", check_failed_units),
    Check("System", check_build),
    Check("System", check_persisted),
    Check("System", check_timers),
    Check("Repository", check_checkout_git),
    Check("Repository", check_secrets),
    Check("Machine state", check_machine_state),
    Check("Proton Drive", check_proton_drive, timeout=25),
    Check("Tailscale", check_tailscale),
    Check("Git checkouts in Proton Drive", check_git_checkouts),
    Check("Backups", check_backup),
    Check("SSH", check_ssh),
    Check("Cable link to the other LLM machine", check_cable_link, lambda config: bool(config.get("llm_direct_link"))),
    Check("Clipboard Sync", check_clipboard_client, lambda config: "hub" in config and not is_hub(config)),
    Check("Headscale", check_headscale, is_hub, timeout=60),
    Check("Jellyfin", check_jellyfin, is_hub),
    Check("Syncthing", check_syncthing, is_hub),
    Check("Clipboard Sync and Pi Remote hubs", check_device_lists, is_hub),
    Check("Media ranking", check_media_ranking, is_hub),
]


def run_check(check: Check, config: dict) -> list[Result]:
    """The check's results, or one line saying why it has none (error, time limit)."""
    outcome: list = []

    def target() -> None:
        try:
            result = check.run(config)
            outcome.append(result if isinstance(result, list) else [result])
        except Exception as error:  # noqa: BLE001 - one broken check must not stop the others
            outcome.append([unknown(check.run.__name__.removeprefix("check_"), f"the check failed: {error!r}")])

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(check.timeout)
    if not outcome:
        return [unknown(check.run.__name__.removeprefix("check_"), f"no answer in {check.timeout:.0f} s")]
    return outcome[0]


def run_checks(config: dict, checks: list[Check] | None = None) -> list[tuple[str, Result]]:
    """Every applicable check, in parallel; results in the order of `checks` (CHECKS)."""
    applicable = [check for check in (CHECKS if checks is None else checks) if check.applies(config)]
    results: list[list[Result]] = [[] for _ in applicable]

    def one(index: int, check: Check) -> None:
        results[index] = run_check(check, config)

    threads = [threading.Thread(target=one, args=(i, c), daemon=True) for i, c in enumerate(applicable)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return [(check.area, result) for check, found in zip(applicable, results) for result in found]


def config_results(config: dict, path: Path = CONFIG) -> list[tuple[str, Result]]:
    if config:
        return []
    return [("System", problem(
        "check settings", f"{path} missing: host-specific checks skipped",
        "rebuild (sudo python build.py update) and reboot",
    ))]


def render(found: list[tuple[str, Result]], hostname: str) -> str:
    lines = [f"x86-64-setup-check on {hostname}"]
    area = None
    for each_area, result in found:
        if each_area != area:
            area = each_area
            lines.append(f"\n{area}")
        lines.append(f"  {SYMBOLS[result.status]} {result.name}: {result.detail}")
        if result.status == PROBLEM and result.fix:
            lines.append(f"      → {result.fix}")
    problems = sum(1 for _, result in found if result.status == PROBLEM)
    lines.append("\n" + (f"{problems} problem{'s' if problems != 1 else ''}" if problems else "Nothing missing or broken"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List what is missing or broken on this machine.")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--config", type=Path, default=CONFIG, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    config = load_config(arguments.config)
    found = config_results(config, arguments.config) + run_checks(config)
    if arguments.json:
        print(json.dumps({
            "host": host(config),
            "problems": sum(1 for _, result in found if result.status == PROBLEM),
            "results": [{"area": area, **asdict(result)} for area, result in found],
        }, indent=1, ensure_ascii=False))
    else:
        print(render(found, host(config)))
    return 1 if any(result.status == PROBLEM for _, result in found) else 0


if __name__ == "__main__":
    sys.exit(main())

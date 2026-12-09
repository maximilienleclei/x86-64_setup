"""What Steam does before a game's first launch, for Proton games started without
it: run the game's install scripts (installscript.vdf, in its folder and in its
_CommonRedist/ folders) in the game's prefix.

    install_scripts.py <wrapper> <game folder>     (env: PROTONPATH, WINEPREFIX, GAMEID)

An install script lists registry entries to write ("Registry") and installers
to run silently ("Run Process": Visual C++ runtimes, DirectX, PhysX, ...). As
Steam does: an installer whose HasRunKey value is set in the prefix already is
skipped (Proton presets those of .NET and XNA, which Wine provides), one for
another Windows version or CPU is skipped, and each that runs gets its HasRunKey
value set. All of a game's pending ones run in one Proton session (a batch
file), through the same sandbox as the game (<wrapper> <game folder> <program>).
Done scripts are remembered in the prefix (installscripts.json, by content): a
launch with nothing new costs a few file reads; a script changed by an update
runs again.

Standard library only: it runs from play/config.py's command, before the game.
"""

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SEARCH_DEPTH = 4
DONE_FILE = "installscripts.json"
WORK_DIR = "drive_c/installscripts"  # In the prefix: the batch and .reg files
WINDOWS_VERSION = "windows 10"       # What Proton reports


# --- Steam's text VDF (KeyValues): keys keep their order and may repeat ---

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|(//[^\n]*)|\[[^\]\n]*\]|([^\s{}"]+)', re.S)


def parse_vdf(text: str) -> list:
    """[(key, value)], a value being a string or such a list."""
    tokens = []
    for quoted, brace, comment, bare in _TOKEN.findall(text):
        if comment:
            continue
        if brace:
            tokens.append(brace)
        elif bare:
            tokens.append(("s", bare))
        else:
            tokens.append(("s", re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), quoted)))
    pos = 0

    def block() -> list:
        nonlocal pos
        out = []
        while pos < len(tokens):
            token = tokens[pos]
            pos += 1
            if token == "}":
                return out
            if token == "{":  # A block without a key (signature blocks): skip it
                block()
                continue
            key = token[1]
            if pos >= len(tokens):
                break
            value = tokens[pos]
            pos += 1
            if value == "{":
                out.append((key, block()))
            elif value == "}":
                out.append((key, ""))
                return out
            else:
                out.append((key, value[1]))
        return out

    return block()


def get(pairs: list, key: str, default=None):
    """The first value of key (letter case ignored)."""
    for k, v in pairs:
        if k.lower() == key.lower():
            return v
    return default


def get_all(pairs: list, key: str) -> list:
    return [v for k, v in pairs if k.lower() == key.lower()]


# --- The prefix's registry (Wine's text files) ---

def _key_parts(path: str) -> tuple[str, list[str]]:
    """("system"|"user", the key's path below its hive) for a Windows key path, in the
    32-bit view Steam (a 32-bit program) reads and writes (HKLM\\Software\\Wow6432Node)."""
    parts = path.replace("/", "\\").split("\\")
    hive, rest = parts[0].upper(), [p for p in parts[1:] if p]
    if rest and rest[0].lower() == "software" and (len(rest) < 2 or rest[1].lower() != "wow6432node"):
        rest.insert(1, "Wow6432Node")
    return ("user" if hive in ("HKEY_CURRENT_USER", "HKCU") else "system"), rest


def _registry_key(path: str) -> tuple[str, str]:
    """("system"|"user", lowercase key path as Wine's .reg files write it)."""
    hive, rest = _key_parts(path)
    return hive, "\\\\".join(rest).lower()


def read_dword(prefix: Path, key: str, name: str) -> int | None:
    """A DWORD value from the prefix's registry files (None: not there)."""
    hive, wanted = _registry_key(key)
    try:
        text = (prefix / f"{hive}.reg").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    section = None
    for line in text.splitlines():
        if line.startswith("["):
            section = line[1:line.index("]")].lower() if "]" in line else None
        elif section == wanted and line.lower().startswith(f'"{name.lower()}"=dword:'):
            return int(line.split(":", 1)[1].strip(), 16)
    return None


# --- What a game's scripts ask for ---

def find_scripts(folder: Path) -> list[Path]:
    found = []
    for root, dirs, files in os.walk(folder):
        level = len(Path(root).relative_to(folder).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if level < SEARCH_DEPTH else []
        found += [Path(root) / f for f in sorted(files) if f.lower() == "installscript.vdf"]
    return found


def windows_path(path: Path | str) -> str:
    return "Z:" + str(path).replace("/", "\\")


def _expand(value: str, folder: Path) -> str:
    return re.sub(r"%INSTALLDIR%", lambda m: windows_path(folder), value, flags=re.I)


def _requirements_met(entry: list) -> bool:
    for key, value in entry:
        key = key.lower()
        if not key.startswith("requirement_"):
            continue
        if key != "requirement_os" or not isinstance(value, list):
            return False  # A CPU vendor's, ... : not for us
        for req, wanted in value:
            req = req.lower()
            if req == "is64bitwindows" and str(wanted) != "1":
                return False
            if req == "ostype" and str(wanted).lower() != WINDOWS_VERSION:
                return False
    return True


def plan(script: Path, folder: Path, prefix: Path) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """(registry writes [(key, type, name, value)], commands) of one install script;
    commands are batch-file lines, with their HasRunKey writes in the registry writes."""
    root = parse_vdf(script.read_text(encoding="utf-8-sig", errors="replace"))
    body = get(root, "installscript", [])
    if not isinstance(body, list):
        return [], []
    writes, commands = [], []
    for key, kinds in (get(body, "registry") or []):
        for kind, values in (kinds if isinstance(kinds, list) else []):
            for name, value in (values if isinstance(values, list) else []):
                writes.append((key, kind.lower(), name, _expand(str(value), folder)))
    ran = set()
    for name, entry in (get(body, "run process") or []):
        if not isinstance(entry, list) or not _requirements_met(entry):
            continue
        has_run_key = get(entry, "hasrunkey")
        minimum = int(get(entry, "minimumhasrunvalue", "1") or 1)
        if has_run_key:
            done = read_dword(prefix, has_run_key, name)
            if (done is not None and done >= minimum) or (has_run_key, name.lower()) in ran:
                continue
        for n in range(1, 10):
            process = get(entry, f"process {n}")
            if not process:
                break
            commands.append(_batch_line(_expand(process, folder), _expand(get(entry, f"command {n}", ""), folder)))
        if has_run_key:
            ran.add((has_run_key, name.lower()))
            writes.append((has_run_key, "dword", name, str(minimum)))
    return writes, commands


def _batch_line(process: str, arguments: str) -> str:
    if process.lower().endswith((".cmd", ".bat")):
        return f'call "{process}" {arguments}'.rstrip()
    return f'start "" /wait "{process}" {arguments}'.rstrip()


def reg_file(writes: list[tuple[str, str, str, str]]) -> str:
    lines = ["REGEDIT4", ""]
    for key, kind, name, value in writes:
        hive, parts = _key_parts(key)
        root = "HKEY_CURRENT_USER" if hive == "user" else "HKEY_LOCAL_MACHINE"
        lines.append(f"[{root}\\{chr(92).join(parts)}]")
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        if kind == "dword":
            lines.append(f'"{escaped}"=dword:{int(value) & 0xFFFFFFFF:08x}')
        else:
            lines.append(f'"{escaped}"="{value.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"')
        lines.append("")
    return "\r\n".join(lines) + "\r\n"


# --- Running them ---

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(wrapper: str, folder: Path, prefix: Path) -> int:
    scripts = find_scripts(folder)
    if not scripts:
        return 0
    done_file = prefix / DONE_FILE
    try:
        done = json.loads(done_file.read_text())
    except (OSError, ValueError):
        done = {}
    pending = [s for s in scripts if done.get(str(s)) != _sha(s)]
    if not pending:
        return 0
    if not (prefix / "system.reg").exists():
        # A new prefix: Proton makes it (and presets the HasRunKeys of what Wine provides)
        subprocess.run([wrapper, str(folder), "cmd", "/c", "exit"], stdin=subprocess.DEVNULL)
    writes, commands = [], []
    for script in pending:
        script_writes, script_commands = plan(script, folder, prefix)
        writes += script_writes
        commands += script_commands
    if writes or commands:
        work = prefix / WORK_DIR
        work.mkdir(parents=True, exist_ok=True)
        (work / "steam.reg").write_text(reg_file(writes), encoding="utf-8")
        batch = ["@echo off", *commands, 'regedit /S "C:\\installscripts\\steam.reg"', ""]
        (work / "run.cmd").write_text("\r\n".join(batch), encoding="utf-8")
        print(f"install scripts: {len(commands)} installer(s), {len(writes)} registry value(s): "
              + "; ".join(shlex.quote(c) for c in commands), flush=True)
        subprocess.run([wrapper, str(folder), "cmd", "/c", "C:\\installscripts\\run.cmd"], stdin=subprocess.DEVNULL)
    for script in pending:
        done[str(script)] = _sha(script)
    tmp = done_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(done, indent=1, sort_keys=True))
    tmp.replace(done_file)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 3 or "WINEPREFIX" not in os.environ:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return run(argv[1], Path(argv[2]), Path(os.environ["WINEPREFIX"]))
    except Exception as e:  # noqa: BLE001 (Never keep the game from starting)
        print(f"install scripts: {e}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

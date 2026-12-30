"""Which Proton build each Windows game plays with, on this machine: the newest installed, unless the game was put
back on an earlier one (the Proton button under Play).

Kept in paths.PROTON_GAMES, next to the builds it names: per machine, as the builds, the prefixes and the graphics
card are. Per game (normalized title): {"worked": [builds the game ran PROVEN_SECONDS with, the latest last],
"use": the build chosen for it (absent: the newest), "options": the players' launch options chosen for it
(play/proton_options.py), "failed": the build it last closed right after starting with,
"why" and "guesses": what its log said then (play/crash_log.py), "tried": the options it has failed with since it last
ran, "saving": how far it saves graphics memory since it ran out of it (play/vram.py), "saving_why": what was seen
the last time, "card": the graphics card's memory then (MiB)}.
x86-64_setup's build reads it too, to keep the builds the games need (config/app/Proton/drop_old_versions.py)."""

import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import paths
from play import proton_options, vram
from play.player_fixes import Fix
from play.player_suggestions import Suggestion

log = logging.getLogger("play.proton")

PROVEN_SECONDS = 10 * 60  # A game that ran this long works with its Proton build (what only shows, the player judges)
FAILED_SECONDS = 60       # One that closed sooner, with a build it never worked with: likely the build's fault
WORKED_KEPT = 2           # The latest builds that worked, per game: the newest one and the one to go back to

_lock = threading.Lock()


def version_key(name: str) -> list:
    """"GE-Proton11-12" -> [..., 11, ..., 12]: numbers compared as numbers."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def installed() -> list[str]:
    """The Proton builds in ~/app/Proton/version (their folders' names), the newest last."""
    try:
        return sorted((d.name for d in paths.PROTON_VERSIONS.iterdir() if (d / "proton").is_file()), key=version_key)
    except OSError:
        return []


def newest() -> str | None:
    return next(reversed(installed()), None)


def find(name: str | None) -> str | None:
    """The installed build of that name, its folder's or its release's ("GE-Proton11-12" is in
    GE-Proton11-12-x86_64). Exact: GE-Proton11-1 isn't GE-Proton11-12."""
    return next((v for v in installed() if name and v.lower() in (name.lower(), f"{name.lower()}-x86_64")), None)


def executable(name: str | None) -> str | None:
    """Its `proton`."""
    build = find(name)
    return str(paths.PROTON_VERSIONS / build / "proton") if build else None


def label(version: str) -> str:
    """As the interface names a build: "GE-Proton11-12-x86_64" -> "GE-Proton 11-12"."""
    return re.sub(r"^(\D*?)(\d)", r"\1 \2", version.removesuffix("-x86_64"), count=1)


def version_in(prefix: Path) -> str | None:
    """The build a prefix was last used with (its folder's name): Proton notes its paths in config_info."""
    try:
        lines = (prefix / "config_info").read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        parts = Path(line).parts
        if "files" in parts[1:]:
            return parts[parts.index("files") - 1]
    return None


# --- Per game ---

def _load() -> dict[str, dict]:
    try:
        data = json.loads(paths.PROTON_GAMES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {title: game for title, game in data.items() if isinstance(game, dict)} if isinstance(data, dict) else {}


def _change(title: str, **values):
    """Set the game's values (None: removed)."""
    with _lock:
        data = _load()
        game = {**data.get(title, {}), **values}
        data[title] = {key: value for key, value in game.items() if value is not None}
        if not data[title]:
            del data[title]
        tmp = paths.PROTON_GAMES.with_suffix(".tmp")
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
            tmp.replace(paths.PROTON_GAMES)
        except OSError as e:
            log.warning(f"Failed to save {paths.PROTON_GAMES}: {e}")


@dataclass(frozen=True)
class Choice:
    """What a game's Proton button offers."""
    newest: str | None = None
    previous: str | None = None  # The last build that worked here, but the newest
    used: str | None = None      # What it plays with
    failed: bool = False         # It closed right after starting, with the one it plays with
    options: tuple[str, ...] = ()  # The players' launch options it plays with
    missing: str | None = None   # The build chosen for it, not installed (yet): it plays with the newest meanwhile
    suggested: tuple[Suggestion, ...] = ()
    fixes: tuple[Fix, ...] = ()  # What single players did when it didn't start
    proven: bool = False         # It has worked here with the build it plays with
    why: str = ""                # It failed: why, as far as its log says
    guesses: tuple[str, ...] = ()  # And the options that may be worth a try, those above and those tried left out
    saving: int = 0              # The step of play/vram.py it plays with: it ran out of graphics memory (0: never)
    saving_why: str = ""         # What was seen then
    card: int | None = None      # The graphics card's memory then (MiB)

    @property
    def launch_options(self) -> tuple[str, ...]:
        """What it starts with: the players' options chosen for it, and those that save graphics memory."""
        return vram.merged(self.options, vram.options(self.saving, self.card))

    @property
    def changed(self) -> bool:
        """Not just the newest build."""
        return self.used != self.newest or bool(self.options) or self.missing is not None or self.saving > 0

    @property
    def tips(self) -> bool:
        """Players suggest something that may repair the game, and nothing was chosen for it."""
        return not self.changed and any(s.options != (proton_options.TASTE,) for s in self.suggested)

    @property
    def others(self) -> bool:
        """There is something to choose."""
        return self.changed or self.previous is not None or bool(self.suggested or self.fixes or self.guesses or self.why)


def choice(title: str, prefix: Path | None = None, suggested: tuple[Suggestion, ...] = (),
           fixes: tuple[Fix, ...] = ()) -> Choice:
    """The game's builds. prefix: a game played before this was kept worked with the build its prefix names."""
    builds = installed()
    if not builds:
        return Choice()
    game = _load().get(title, {})
    worked = game.get("worked") or ([version_in(prefix)] if prefix else [])
    previous = next((v for v in reversed(worked) if v in builds and v != builds[-1]), None)
    wanted = game.get("use")
    used = find(wanted) or builds[-1]
    options = tuple(o for o in game.get("options", []) if isinstance(o, str) and proton_options.known(o))
    missing = wanted if wanted and find(wanted) is None else None
    failed = game.get("failed") == used
    known = {*options, *(o for s in suggested for o in s.options), *(f.option for f in fixes), *game.get("tried", [])}
    guesses = tuple(g for g in game.get("guesses", []) if g not in known and proton_options.known(g)) if failed else ()
    saving = game.get("saving") if isinstance(game.get("saving"), int) else 0
    card = game.get("card") if isinstance(game.get("card"), int) else None
    return Choice(builds[-1], previous, used, failed, options, missing,
                  tuple(s for s in suggested if s.build is None or find(s.build) != builds[-1]), fixes,
                  used in game.get("worked", []), game.get("why", "") if failed else "", guesses,
                  max(0, min(saving, vram.STEPS)), str(game.get("saving_why", "")), card)


def choose(title: str, version: str | None, options: tuple[str, ...] = (), saving: bool = True):
    """The game plays with version from now on (None or the newest: always the newest one, of later builds too),
    and these launch options. saving False: no longer saves graphics memory (play/vram.py), as it did before it ran
    out of it."""
    off = {} if saving else {"saving": None, "saving_why": None, "card": None}
    _change(title, use=None if version is None or find(version) == newest() else version, options=list(options) or None,
            failed=None, **off)


def ran_out_of_memory(title: str, why: str, card: int | None) -> int:
    """It ran out of graphics memory (what said so: why): it saves one step more from its next start on, up to
    play/vram.py's last. The step it's at now."""
    game = _load().get(title, {})
    step = min((game.get("saving") if isinstance(game.get("saving"), int) else 0) + 1, vram.STEPS)
    _change(title, saving=step, saving_why=why, card=card if card else game.get("card"))
    return step


def record_run(title: str, version: str, seconds: float, before: str | None = None, diagnose=None):
    """The game ran that long with that build. before: the build its prefix was used with until then.
    diagnose: called if it failed, for its play.crash_log.Diagnosis."""
    game = _load().get(title, {})
    worked = game.get("worked") or ([before] if before else [])
    if seconds >= PROVEN_SECONDS:
        worked = [v for v in worked if v != version] + [version]
        _change(title, worked=worked[-WORKED_KEPT:], failed=None, why=None, guesses=None, tried=None)
    elif seconds < FAILED_SECONDS and (version not in worked or game.get("options")):
        said = diagnose() if diagnose else None
        tried = list(dict.fromkeys([*game.get("tried", []), *game.get("options", [])]))
        _change(title, worked=worked or None, failed=version, tried=tried or None,
                why=said.why if said else None, guesses=list(said.guesses) or None if said else None)
    elif worked != game.get("worked", []):
        _change(title, worked=worked)  # (Its prefix names the new build from now on)

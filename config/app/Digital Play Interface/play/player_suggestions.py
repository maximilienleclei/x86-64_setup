"""What other players say makes a game work: Proton builds and launch options from ProtonDB's reports.

ProtonDB publishes all its reports about once a month (github.com/bdefore/protondb-data, Open Database License).
The newest file (70 MB) is downloaded whole, so nobody is told which games are here, and boiled down to
paths.PLAYER_SUGGESTIONS (every Steam game's, by app ID):

    python -m play.player_suggestions        (run by the interface now and then, ui/interface/player_suggestions.py)

A suggestion needs several players of the past year for whom the game works, and has to stand out for that game: an
option many use everywhere is a matter of taste, a build many name the same month was just the newest. Only the
options of play/proton_options.py, only GE-Proton builds (Valve's come with Steam alone). Counted per make of
graphics card too: their problems differ."""

import codecs
import functools
import json
import re
import sys
import tarfile
import tempfile
import time
import unicodedata
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import paths
from play import player_fixes, proton_options

LISTING = "https://api.github.com/repos/bdefore/protondb-data/contents/reports"
FORMAT = 3                  # Of the file made: another one is made again
DAYS = 365
MIN_PLAYERS = 5             # Who say the same
MIN_SHARE = 0.10            # Of the game's players
OPTION_LIFT = 2.5           # Times as common as for the average game
BUILD_LIFT, BUILD_SHARE = 3, 0.20  # The same for a build: as expected from the months; of those who name one
MIN_CARD_REPORTS = 20       # Fewer reports with this make of card: everybody's
SHOWN = 3
# Games the library has under another name than Steam (_name()'s of it): the same program, not a remaster of it
OTHER_NAMES = {
    "assassinscreedivblackflag": 242050, "baldursgateiii": 1086940, "callofdutymodernwarfareii2022": 3595230,
    "callofdutymodernwarfareiii2023": 3595270, "control": 870780, "crashbandicoot4itsabouttime": 1378990,
    "crimsondesert": 3321460, "dynastywarriorsorigin": 2384580, "forzamotorsport2023": 2440510, "ghostoftsushima": 2215430,
    "godofwar2018": 1593500, "horizonforbiddenwest": 2420110, "horizonzerodawn": 1151640, "marvelsspiderman": 1817070,
    "microsoftflightsimulator2020": 1250410, "sekiroshadowsdietwice": 814380, "sonicgenerations": 71340,
    "ageofempiresiv": 1466860, "thelegendofheroestrailsintheskyfc": 251150, "unchartedlegacyofthievescollection": 1659420,
    "legobatmanlegacyofthedarkknight": 2215200, "easportsfc27": 4080220, "battlefield6": 2807960,
}
MONTH = 30 * 86400


# --- Making the file ---

def newest_dump() -> tuple[str, str] | None:
    """(name, URL) of the newest reports file."""
    def when(entry):
        try:
            return time.strptime(entry["name"], "reports_%b%d_%Y.tar.gz")
        except ValueError:
            return time.gmtime(0)
    with urllib.request.urlopen(urllib.request.Request(LISTING, headers={"User-Agent": "Mozilla/5.0"}),
                                timeout=30) as response:
        entries = [e for e in json.load(response) if e["name"].endswith(".tar.gz") and when(e) > time.gmtime(0)]
    entry = max(entries, key=when, default=None)
    return (entry["name"], entry["download_url"]) if entry else None


def reports(archive: Path):
    """Its reports, one at a time: the file is 500 MB of JSON, several GB once read whole."""
    decoder = json.JSONDecoder()
    with tarfile.open(archive, "r:gz") as tar:
        stream = next(f for m in tar if m.isfile() and m.name.endswith(".json") and (f := tar.extractfile(m)))
        utf8 = codecs.getincrementaldecoder("utf-8")("replace")
        text, at, ended = "", 0, False
        while True:
            while at < len(text) and text[at] in " \t\r\n,[":
                at += 1
            try:
                report, at = decoder.raw_decode(text, at)
                yield report
                continue
            except ValueError:
                if ended:
                    return
            block = stream.read(1 << 20)
            ended = not block
            text, at = text[at:] + utf8.decode(block, ended), 0


def card_make(gpu: str) -> str:
    gpu = gpu.lower()
    if re.search(r"nvidia|geforce|\brtx\b|\bgtx\b", gpu):
        return "nvidia"
    return "amd" if re.search(r"\bamd\b|radeon|\bati\b", gpu) else ""


def _build(responses: dict) -> str | None:
    """The GE-Proton build named, as its release ("GE-Proton9-20"); any other Proton: its name; none: None."""
    name = str(responses.get("customProtonVersion") or responses.get("protonVersion") or "").strip()
    return name.removesuffix("-x86_64") or None


@dataclass
class _Game:
    reports: Counter = field(default_factory=Counter)                                  # card -> how many
    options: dict = field(default_factory=lambda: defaultdict(Counter))                # card -> option -> players
    builds: list = field(default_factory=list)                                         # (month, build)


def _name(title: str) -> str:
    """The title as names are compared: letters and digits only ("Call of Duty®: Black Ops" is "callofdutyblackops")."""
    plain = unicodedata.normalize("NFKD", re.sub("[™®©]", "", title)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower().replace("&", "and"))


def boil_down(all_reports) -> tuple[dict[str, dict], dict[str, list], dict[str, str]]:
    """{app ID: {card ("": every): {"players": n, "suggestions": [{"options": [...]} or {"build": ...}, "players": k,
    "of": n}, ...]}}}, {app ID: single players' fixes (play/player_fixes.py)}, and {_name(): app ID} of those games."""
    titles, count = {}, Counter()
    fixes = defaultdict(list)
    games: dict[str, _Game] = defaultdict(_Game)
    kept = []
    latest = 0
    for report in all_reports:
        responses, stamp = report.get("responses") or {}, report.get("timestamp") or 0
        if responses.get("verdict") != "yes":
            continue
        latest = max(latest, stamp)
        app = str(((report.get("app") or {}).get("steam") or {}).get("appId"))
        count[app] += 1
        titles[app] = (report.get("app") or {}).get("title") or titles.get(app, "")
        fix = player_fixes.of_report(report)
        if fix:
            fixes[app].append(fix)
        kept.append((stamp, app,
                     card_make(str((report.get("systemInfo") or {}).get("gpu", ""))),
                     frozenset(proton_options.found_in(str(responses.get("launchOptions") or ""))), _build(responses)))
    usual, months = Counter(), defaultdict(Counter)
    total = 0
    for stamp, app, card, options, build in kept:
        if stamp < latest - DAYS * 86400:
            continue
        game, month = games[app], (latest - stamp) // MONTH
        total += 1
        usual.update(options)
        for make in {"", card}:
            game.reports[make] += 1
            game.options[make].update(options)
        if build:
            months[month][build] += 1
            game.builds.append((month, build))

    out = {}
    for app, game in games.items():
        builds = _outstanding_builds(game, months)
        cards = {}
        for card, players in game.reports.items():
            if card and players < MIN_CARD_REPORTS:
                continue
            found = [{"options": [option], "players": n, "of": players}
                     for option, n in game.options[card].most_common()
                     if n >= MIN_PLAYERS and n / players >= max(MIN_SHARE, OPTION_LIFT * usual[option] / total)]
            cards[card] = sorted(builds + found, key=lambda s: -s["players"] / s["of"])[:SHOWN]
        if any(cards.values()):
            out[app] = cards
    fixed = {app: best for app, found in fixes.items() if (best := player_fixes.best(found, latest))}
    # (A game on Steam twice: the one with more reports, whether there's something about it or not)
    names = {_name(titles[app]): app for app, _ in reversed(count.most_common())}
    return out, fixed, {name: app for name, app in names.items() if name and (app in out or app in fixed)}


def _outstanding_builds(game: _Game, months) -> list[dict]:
    found = []
    named = len(game.builds)
    for build, n in Counter(b for _, b in game.builds).items():
        if n < MIN_PLAYERS or n / named < BUILD_SHARE or not re.fullmatch(r"GE-Proton\d+-\d+", build):
            continue
        expected = sum(months[month][build] / months[month].total() for month, _ in game.builds)
        if n >= BUILD_LIFT * expected:
            found.append({"build": build, "players": n, "of": named})
    return found


def update() -> bool:
    """Make the file again if there are newer reports; whether it was."""
    dump = newest_dump()
    if dump is None or _read().get("dump") == dump[0]:
        paths.PLAYER_SUGGESTIONS.touch()  # (Asked: not again for a while)
        return False
    with tempfile.TemporaryDirectory(prefix="protondb-") as folder:
        archive = Path(folder) / "reports.tar.gz"
        urllib.request.urlretrieve(dump[1], archive)
        games, fixes, names = boil_down(reports(archive))
    if not games:
        raise ValueError(f"No suggestion in {dump[0]}")
    tmp = paths.PLAYER_SUGGESTIONS.with_suffix(".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps({"format": FORMAT, "dump": dump[0], "source": "ProtonDB.com, Open Database License",
                               "games": games, "fixes": fixes, "names": names}), encoding="utf-8")
    tmp.replace(paths.PLAYER_SUGGESTIONS)
    return True


def outdated() -> bool:
    """The file is missing, or as an earlier version of this wrote it."""
    return not _read()


# --- Reading it ---

@dataclass(frozen=True)
class Suggestion:
    players: int
    of: int
    build: str | None = None        # A GE-Proton release ("GE-Proton9-20"); None: the newest build
    options: tuple[str, ...] = ()


_cache: tuple[float, dict] = (0.0, {})


def _read() -> dict:
    global _cache
    try:
        stamp = paths.PLAYER_SUGGESTIONS.stat().st_mtime
        if _cache[0] != stamp:
            data = json.loads(paths.PLAYER_SUGGESTIONS.read_text(encoding="utf-8"))
            _cache = (stamp, data if data.get("format") == FORMAT else {})
    except (OSError, ValueError, AttributeError):
        return {}
    return _cache[1]


@functools.cache
def this_card() -> str:
    """The make of this machine's graphics card (a laptop with two: the NVIDIA one, which games use)."""
    makes = set()
    for vendor in Path("/sys/class/drm").glob("card?/device/vendor"):
        try:
            makes.add({"0x10de": "nvidia", "0x1002": "amd"}.get(vendor.read_text().strip(), ""))
        except OSError:
            pass
    return "nvidia" if "nvidia" in makes else "amd" if "amd" in makes else ""


def app_id(game) -> int | None:
    """The Steam game ProtonDB knows the game (library.registry.Game) as: its own, or the one of that name."""
    if game.steam_app_id:
        return game.steam_app_id
    found = _read().get("names", {}).get(_name(game.title)) or OTHER_NAMES.get(_name(game.title))
    return int(found) if found else None


def suggestions(app_id: int | None, card: str | None = None) -> list[Suggestion]:
    """The players' for the Steam game, the most shared first."""
    cards = _read().get("games", {}).get(str(app_id), {})
    found = cards.get(this_card() if card is None else card, cards.get("", []))
    return [Suggestion(s["players"], s["of"], s.get("build"), tuple(s.get("options", []))) for s in found]


def fixes(app_id: int | None, newest: str | None, card: str | None = None) -> list[player_fixes.Fix]:
    """What single players did, but what suggestions() says already. newest: the build games play with, no reason to choose it."""
    already = {what for s in suggestions(app_id, card) for what in (s.build, *s.options)} - {None}
    return player_fixes.shown(_read().get("fixes", {}).get(str(app_id), []), this_card() if card is None else card,
                              (newest or "").removesuffix("-x86_64"), already)


if __name__ == "__main__":
    print("New suggestions" if update() else "Nothing newer")
    sys.exit(0)

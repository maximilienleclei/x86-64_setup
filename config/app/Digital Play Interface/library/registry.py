"""Central game registry: the games come from games.tsv, their ranks from merge.json.

games.tsv (the play list, public) is the source of truth for which games exist and how
they're named. Where each one comes from is in data/sources.tsv (personal, gitignored), a
row matched to its game by Game and Date: without it, every game is listed, but
none can be downloaded from Steam or by torrent. merge.json (library/merge/run.py output) holds the scraped ranks;
each listed game is matched to an entry there to get its rankings.

Identity: a game matched in merge.json keeps that entry's key as normalized_title
(launch.json, art cache, logo positions are keyed on it) and its display_title as
`title` (save backups / Proton prefixes use it). `name` is always the games.tsv
spelling and is what the UI shows.
"""

import csv
import hashlib
import json
import logging
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from paths import GAMES_FILE, SOURCES_FILE

log = logging.getLogger("library.registry")


@dataclass
class Ranking:
    """A single ranking entry."""

    source: str
    curr_rank: int
    prev_rank: int | None = None

    @property
    def rank(self) -> int:
        return self.curr_rank

    @property
    def change(self) -> int | None:
        """Rank change (positive = improved, negative = dropped)."""
        if self.prev_rank is None:
            return None
        return self.prev_rank - self.curr_rank


@dataclass
class Game:
    """Game with rankings from multiple sources."""

    id: int
    title: str
    normalized_title: str
    rankings: list[Ranking] = field(default_factory=list)
    # Name shown in the UI (games.tsv spelling). `title` stays the identity for prefixes.
    name: str = ""
    # Key of its save backups (their folder's name): `name`, plus " (YEAR)" when
    # several games share that name (DOOM 1993 and 2016); set by build_games
    save_name: str = ""
    system: str = ""        # games.tsv System column (emulator/platform)
    platform: str = ""      # games.tsv Platform column ("Nintendo GameCube": its platform folder's name, undated)
    release_date: str = ""  # games.tsv Date column (YYYY-MM-DD)
    follows: str = ""       # games.tsv Follows column: name of the previous title in the series
    source: str = ""        # sources.tsv Source column (a Web Browser game's URL)
    incompatible: bool = False  # In incompatible.json: doesn't run on Linux
    # Series links resolved from `follows` (see link_series)
    previous: "Game | None" = field(default=None, repr=False, compare=False)
    next_titles: list["Game"] = field(default_factory=list, repr=False, compare=False)

    def __post_init__(self):
        if not self.name:
            self.name = self.title
        if not self.save_name:
            self.save_name = self.name

    @property
    def steam_app_id(self) -> int | None:
        """sources.tsv Source "Steam (APPID, account)": installable with steamcmd."""
        return _steam_id({"Source": self.source})

    @property
    def steam_account(self) -> str | None:
        """The Steam account steamcmd installs it with (sources.tsv Source
        "Steam (APPID, account)"; family-shared games: the account they're shared to)."""
        m = _STEAM_SOURCE.fullmatch(self.source.strip())
        return m.group(2) if m else None

    @property
    def torrent_hash(self) -> str | None:
        """sources.tsv Source a torrent's infohash (40 hex digits): downloadable with qBittorrent
        (play/qbittorrent.py)."""
        source = self.source.strip().lower()
        return source if _TORRENT_SOURCE.fullmatch(source) else None

    @property
    def steam_download(self) -> bool:
        """Downloadable from Steam (steamcmd): a Windows game with an app id and the account it's on."""
        return self.steam_app_id is not None and bool(self.steam_account) and self.system == "Windows"

    @property
    def torrent_download(self) -> bool:
        """Downloadable with qBittorrent: its torrent, the game not Windows-only."""
        return bool(self.torrent_hash) and not self.windows_only

    @property
    def windows_only(self) -> bool:
        """sources.tsv Source "Windows Steam (APPID)", or in incompatible.json: doesn't run on Linux
        (played in Windows where there is one: play/other_system.py)."""
        return self.incompatible or self.source.startswith("Windows Steam")

    @property
    def windows_steam_id(self) -> int | None:
        """The app id of a "Windows Steam (APPID)" Source."""
        m = _WINDOWS_STEAM_SOURCE.fullmatch(self.source.strip())
        return int(m.group(1)) if m else None

    @property
    def live_rankings(self) -> list[Ranking]:
        """Rankings the game is still on (excludes sources it dropped out of, curr_rank == -1).

        `rankings` keeps the dropped ones so the rank table can still show them,
        but they don't count as a source for dots, sorting or filtering.
        """
        return [r for r in self.rankings if r.curr_rank > 0]

    @property
    def source_ids(self) -> set[str]:
        return {r.source for r in self.live_rankings}

    @property
    def source_count(self) -> int:
        return len(self.live_rankings)

    @property
    def best_rank(self) -> int:
        live = self.live_rankings
        if not live:
            return 9999
        return min(r.curr_rank for r in live)

    def get_ranking(self, source_id: str) -> Ranking | None:
        for r in self.rankings:
            if r.source == source_id:
                return r
        return None


MERGED_FILE = Path(__file__).parent / "merge" / "merge.json"

_games: list[Game] | None = None
_load_lock = threading.Lock()


def _read_tsv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return [row for row in csv.DictReader(f, delimiter="\t") if (row.get("Game") or "").strip()]


def _read_games_tsv() -> list[dict]:
    """games.tsv's rows, each with its Source from sources.tsv."""
    return add_sources(_read_tsv(GAMES_FILE), _read_tsv(SOURCES_FILE))


def _row_key(row: dict) -> tuple[str, str]:
    # The name alone isn't enough: DOOM is two games
    return row["Game"].strip(), (row.get("Date") or "").strip()


def add_sources(rows: list[dict], sources: list[dict]) -> list[dict]:
    """The rows with their Source ("" without one). A row of either file that has none in the
    other is logged: a name or date changed in one file only loses the game its source."""
    by_key = {_row_key(row): (row.get("Source") or "").strip() for row in sources}
    if sources:  # No sources.tsv at all: someone else's checkout, nothing to say
        listed = {_row_key(row) for row in rows}
        for name, date in sorted(listed - by_key.keys()):
            log.warning(f"{name} ({date}) is in games.tsv, not in sources.tsv")
        for name, date in sorted(by_key.keys() - listed):
            log.warning(f"{name} ({date}) is in sources.tsv, not in games.tsv")
    return [{**row, "Source": by_key.get(_row_key(row), "")} for row in rows]


def _read_merged() -> dict:
    if not MERGED_FILE.exists():
        return {}
    with open(MERGED_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _read_fix() -> dict:
    from .merge.run import FIX_FILE
    try:
        with open(FIX_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _read_merges(fix: dict) -> dict[str, str]:
    from .merge.run import normalize_title
    return {normalize_title(k): normalize_title(v) for k, v in fix.get("merges", {}).items()}


def _read_collections(fix: dict) -> dict[str, list[str]]:
    from .merge.run import normalize_title
    return {normalize_title(k): v for k, v in fix.get("collections", {}).items()}


def apply_collections(games: list[Game], merged: dict, collections: dict[str, list[str]]) -> None:
    """Give each member game the ranks of collections it's part of (e.g. Halo 3 gets the
    Master Chief Collection's). Per source the better rank wins (member's own or collection's)."""
    from .merge.run import normalize_title, loose_key, rank_key

    by_key: dict[str, Game] = {}
    for g in games:
        by_key.setdefault(loose_key(g.normalized_title), g)
    for g in games:
        for t in (g.name, g.title):
            by_key.setdefault(loose_key(normalize_title(t)), g)

    for collection, members in collections.items():
        entry = merged.get(collection)
        if not entry:
            continue
        ranks = _rankings(entry)
        for member in members:
            game = by_key.get(loose_key(normalize_title(member)))
            if game is None or game.normalized_title == collection:
                continue
            own = {r.source: r for r in game.rankings}
            for r in ranks:
                if r.source not in own or rank_key(r.curr_rank) < rank_key(own[r.source].curr_rank):
                    own[r.source] = Ranking(r.source, r.curr_rank, r.prev_rank)
            game.rankings = list(own.values())


def _read_steam_ids() -> dict[str, int]:
    """normalized_title -> Steam app id from the launch configs (to tell same-named games apart)."""
    from paths import LAUNCH_CONFIGS
    launch_file = LAUNCH_CONFIGS
    try:
        with open(launch_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    return {k: v["steam_app_id"] for k, v in data.items() if isinstance(v, dict) and v.get("steam_app_id")}


def _read_incompatible() -> set[str]:
    """normalized titles of the games that can't run on Linux, but those whose Source says so."""
    from paths import INCOMPATIBLE_GAMES
    try:
        return set(json.loads(INCOMPATIBLE_GAMES.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return set()


def _rankings(entry: dict) -> list[Ranking]:
    return [
        Ranking(source=c["source"], curr_rank=c["curr_rank"], prev_rank=c.get("prev_rank"))
        for c in entry.get("collections", [])
        if isinstance(c, dict)
    ]


def _names_year(entry: dict, key: str, row: dict) -> bool:
    """Whether the merge.json entry names the row's release year ("God of War (2018)")."""
    year = (row.get("Date") or "")[:4]
    text = f"{key} {entry.get('display_title', '')}"
    return bool(year) and re.search(rf"\b{year}\b", text) is not None


# sources.tsv Source of a Steam game: "Steam (2280, account_b)" (app id, account)
_STEAM_SOURCE = re.compile(r"Steam \((\d+)(?:,\s*([^)\s]+))?\)")
_WINDOWS_STEAM_SOURCE = re.compile(r"Windows Steam \((\d+)\)")
_TORRENT_SOURCE = re.compile(r"[0-9a-f]{40}")


def _steam_id(row: dict) -> int | None:
    """sources.tsv Source "Steam (2280, account_b)" -> 2280."""
    m = _STEAM_SOURCE.fullmatch((row.get("Source") or "").strip())
    return int(m.group(1)) if m else None


def build_games(
    rows: list[dict], merged: dict, merges: dict[str, str], steam_ids: dict[str, int] | None = None
) -> list[Game]:
    """One Game per games.tsv row, with ranks looked up in merge.json.

    Matching: exact normalized title, then punctuation-insensitive, then fix.json
    merges - unless several listed games map onto the same merge target, which
    makes it a collection (e.g. Halo 3 / Halo: Reach -> Master Chief Collection)
    that none of them should inherit.

    A merge.json key "<title> <year>" matching the row's release year is tried
    first (e.g. "star wars: battlefront 2 2005").

    The same title listed twice (e.g. DOOM 1993 and 2016): one row gets the entry
    (its ranks, and its key so launch config/art stay linked); the others get the
    year appended. The entry goes to, in order: the row whose year the entry names
    ("God of War (2018)"), the row whose Steam app id (Source column) is the one in
    the key's launch config (steam_ids), else the first row.
    """
    steam_ids = steam_ids or {}
    from .merge.run import normalize_title, loose_key

    by_loose: dict[str, str] = {}
    for key in merged:
        by_loose.setdefault(loose_key(key), key)

    def lookup(normalized: str) -> str | None:
        if normalized in merged:
            return normalized
        return by_loose.get(loose_key(normalized))

    titles = [row["Game"].strip() for row in rows]
    claims: dict[str, set[str]] = {}
    for title in titles:
        normalized = normalize_title(title)
        if lookup(normalized) is None and normalized in merges:
            claims.setdefault(merges[normalized], set()).add(normalized)
    collections = {target for target, srcs in claims.items() if len(srcs) > 1}

    # Candidate merge.json entry per row
    candidates: list[str | None] = []
    for row, title in zip(rows, titles):
        normalized = normalize_title(title)
        year = (row.get("Date") or "")[:4]
        key = lookup(f"{normalized} {year}") if year else None
        if key is None:
            key = lookup(normalized)
        if key is None and merges.get(normalized) not in (None, *collections):
            key = lookup(merges[normalized])
        candidates.append(key)

    # Each entry goes to one row (see docstring)
    def priority(i: int, key: str) -> tuple[bool, bool]:
        steam_id = _steam_id(rows[i])
        return (
            _names_year(merged[key], key, rows[i]),
            steam_id is not None and steam_ids.get(key) == steam_id,
        )

    owner: dict[str, int] = {}
    for i, key in enumerate(candidates):
        if key is None:
            continue
        if key not in owner or priority(i, key) > priority(owner[key], key):
            owner[key] = i
    used: set[str] = set(owner)

    games: list[Game] = []
    for i, (row, name) in enumerate(zip(rows, titles)):
        key = candidates[i]
        if key is not None and owner.get(key) == i:
            entry = merged[key]
            normalized_title, title, rankings = key, entry.get("display_title", name), _rankings(entry)
        else:
            normalized_title, title, rankings = normalize_title(name), name, []
            if normalized_title in used:  # Same title listed twice: tell them apart by year
                year = (row.get("Date") or "")[:4]
                normalized_title = f"{normalized_title} {year}".strip()
                title = f"{name} ({year})" if year else name
                base, n = normalized_title, 2
                while normalized_title in used:
                    normalized_title, n = f"{base} {n}", n + 1
            used.add(normalized_title)

        games.append(Game(
            id=int(hashlib.md5(normalized_title.encode()).hexdigest()[:8], 16) & 0x7FFFFFFF,
            title=title,
            normalized_title=normalized_title,
            rankings=rankings,
            name=name,
            system=(row.get("System") or "").strip(),
            platform=(row.get("Platform") or "").strip(),
            release_date=(row.get("Date") or "").strip(),
            follows=(row.get("Follows") or "").strip(),
            source=(row.get("Source") or "").strip(),
        ))

    shared = {n for n, count in Counter(g.name for g in games).items() if count > 1}
    for g in games:
        year = g.release_date[:4]
        g.save_name = f"{g.name} ({year})" if g.name in shared and year else g.name
    return games


def link_series(games: list[Game]) -> None:
    """Resolve each game's Follows name to the previous Game, and fill next_titles.

    Follows names a games.tsv Game; when several rows share that name (DOOM 1993
    and 2016), the latest one released on or before this game is meant (DOOM II
    follows DOOM 1993, DOOM Eternal follows DOOM 2016).
    """
    by_name: dict[str, list[Game]] = {}
    for g in games:
        by_name.setdefault(g.name, []).append(g)
    for g in games:
        g.previous, g.next_titles = None, []
    for g in games:
        candidates = [c for c in by_name.get(g.follows, []) if c is not g]
        if not candidates:
            continue
        earlier = [c for c in candidates if c.release_date <= g.release_date]
        prev = max(earlier, key=lambda c: c.release_date) if earlier else min(candidates, key=lambda c: c.release_date)
        g.previous = prev
        prev.next_titles.append(g)
    for g in games:
        g.next_titles.sort(key=lambda c: c.release_date)


def get_all_games() -> list[Game]:
    """Every game of games.tsv (read once, then kept)."""
    global _games
    with _load_lock:
        if _games is None:
            fix, merged = _read_fix(), _read_merged()
            games = build_games(_read_games_tsv(), merged, _read_merges(fix), _read_steam_ids())
            apply_collections(games, merged, _read_collections(fix))
            link_series(games)
            incompatible = _read_incompatible()
            for g in games:
                g.incompatible = g.normalized_title in incompatible
            _games = games
        return list(_games)

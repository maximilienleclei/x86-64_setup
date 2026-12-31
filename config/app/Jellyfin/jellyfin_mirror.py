#!/usr/bin/python
"""Keep Jellyfin's state in Proton Drive as plain files, and refill an empty Jellyfin from them.

Jellyfin's own database is an SQLite file that Proton Drive must not sync while it
is written, and its item IDs are derived from file paths. What is worth keeping
is mirrored instead, keyed by TMDB/TVDB/IMDb IDs (so it still applies to media
downloaded again under other names):

    ~/consume/app/Jellyfin/
        state.json   libraries, collections, and per film/series/episode:
                     watched, play count, resume position, favourite, art list
        art/         every image Jellyfin shows (posters, backdrops, logos, ...)
        config/      the server settings (system.xml, encoding.xml, network.xml,
                     branding.xml: its custom CSS)
        plugins/     the installed plugins and their settings

What this repository decides is put back instead, whenever Jellyfin's differs
(config/app/Jellyfin/settings/, installed in /usr/local/lib/x86-64-setup/jellyfin):
custom.css, the custom CSS every client loads; settings.toml, the plugins, the
libraries hidden from the user, some library settings, music's album artists
(each album's and track's the artist folder it is in) and album names (its folder's),
music's lyrics, fetched from lrclib.net for each track as soon as Jellyfin has it, so
before it is played, and each album's official cover, from Apple Music's catalogue,
written into the album's folder (a Singles folder's: the artist's photo).

Commands:
    prepare   Run by the launcher before Jellyfin starts: on a fresh machine,
              put the settings and plugins back; give Jellyfin this mirror's API
              key (written into its database while it is stopped).
    run       The service: a pass whenever something changed (Watch, below), which puts
              back the repository's settings, gives each item Jellyfin shows for the
              first time the state saved for it, then writes what Jellyfin shows into the
              mirror. Jellyfin is the truth for what it shows; what it doesn't show (media
              not on the disk yet) is kept.
    once      One pass of `run`.
    init      Create an empty mirror (once, for a Jellyfin that has none yet).

The bookkeeping of this machine (API key, which Jellyfin items were already
matched) is in ~/app/Jellyfin/mirror, next to Jellyfin's own state: a fresh
Jellyfin comes with a fresh one, so everything it shows is matched again.

What wakes `run` (nothing on a timer but a daily pass, for the slow retries):
    - Jellyfin's Webhook plugin (installed and set up by the mirror): an item added or
      deleted, a user's watched state or favourite saved, a playback stopped, a user made;
      it posts them to WEBHOOK_PORT on this machine. An item added is looked at again a
      little later (FOLLOW_UP), once its metadata (its IDs) is in. (Its other entry the mirror
      sets up, PLAYBACK_WEBHOOK, tells qBittorrent's speeds of each playback.)
    - Jellyfin's journal: a task done (a library scan: new items are matched after it), and
      Jellyfin started (also how the first pass waits for it).
    - inotify: the mirror's folder (state and art arriving through Proton Drive), Jellyfin's
      settings files (a setting changed in the dashboard).
    - inotify: every folder of the music libraries. Jellyfin's own watcher rescans a folder only
      after a minute without any change in it, and a download that never pauses that long (an
      album after another, through Proton Drive) postponed it for hours: the mirror asks for the
      scan itself, MUSIC_DELAY after a file arrives, at most every MUSIC_EVERY.
A pass that leaves work for the next (lyrics, covers: a few each) is followed by another at
once. Changes come in bursts: a pass starts once they have settled (SETTLE).
"""

import base64
import ctypes
import hashlib
import json
import logging
import os
import re
import secrets
import select
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

JELLYFIN_HOME = Path("/home/max/app/Jellyfin")
CONFIG_DIR = JELLYFIN_HOME / ".config/jellyfin"
DATA_DIR = JELLYFIN_HOME / ".local/share/jellyfin"
DATABASE = DATA_DIR / "data/jellyfin.db"
LOCAL_DIR = JELLYFIN_HOME / "mirror"
MIRROR_DIR = Path("/home/max/consume/app/Jellyfin")  # Only the desktop runs Jellyfin
SETTINGS_DIR = Path("/usr/local/lib/x86-64-setup/jellyfin")  # config/app/Jellyfin/settings/
SERVER = "http://127.0.0.1:8096"  # Plus its Base URL (server_url())
SERVICE = "jellyfin.service"

DAILY = 24 * 3600  # A pass at least this often: the retries of lyrics, covers and art
SETTLE = 5  # Seconds without a change before a pass starts
SETTLE_MAX = 60  # However busy, a pass starts after this
FOLLOW_UP = 120  # Seconds after an item added: its metadata (its IDs) fetched, it is looked at again
MUSIC_DELAY = 30  # Seconds after a file arrives in a music library before Jellyfin is asked to scan it
MUSIC_EVERY = 120  # However busy the downloads, at most one such scan this often
WEBHOOK_PORT = 47128  # On 127.0.0.1: where Jellyfin's Webhook plugin posts (Jellyfin is on the host's network)
WEBHOOK_PLUGIN = "Webhook"
WEBHOOK_NAME = "x86-64-setup mirror"
# What Jellyfin tells: the changes the mirror keeps or acts on (a playback's progress is not one:
# its stop is)
WEBHOOK_TYPES = ["ItemAdded", "ItemDeleted", "UserDataSaved", "PlaybackStop", "UserCreated"]
# The Webhook plugin's other entry of this setup's: each playback's start, progress and stop, to
# qBittorrent's speeds (config/app/qBittorrent/transfer_speed.py's PLAYBACK_PORT), which then give the
# hard drive to the film
PLAYBACK_WEBHOOK = ("x86-64-setup qBittorrent speed", 47129, ["PlaybackStart", "PlaybackProgress", "PlaybackStop"])
# Jellyfin's journal lines that wake the mirror: a task done, Jellyfin started
JOURNAL_WAKE = re.compile(r"TaskManager: .+ Completed after|Main: Startup complete")
# Whose watched state, resume positions and favourites are mirrored: the user the
# devices log in with (not an administrator; doc/ARCHITECTURE.md, Jellyfin)
USER = "max"
ART_WAIT = 24 * 3600  # How long a new item waits for its art to arrive through Proton Drive
RESTART_EVERY = 3600  # At most one Jellyfin restart (API key, new plugin) per hour
CONFIG_FILES = ("system.xml", "encoding.xml", "network.xml", "branding.xml")
API_KEY_NAME = "x86-64-setup mirror"
LRCLIB = "https://lrclib.net/api"
LRCLIB_PAUSE = 1  # Seconds between two lrclib.net requests: it refuses bursts
LYRICS_PER_PASS = 30  # Tracks asked about per pass: a new album in one pass, the backlog in a few
LYRICS_RETRY = 7 * 24 * 3600  # A track lrclib.net doesn't know is asked again a week later
LYRICS_DURATION_SLACK = 3  # Seconds a search result's length may differ from the track's
USER_AGENT = "x86-64-setup jellyfin-mirror"
ITUNES = "https://itunes.apple.com"  # Apple Music's catalogue: the labels' own artwork
ITUNES_PAUSE = 3  # Seconds between two queries: it allows about 20 a minute
COVERS_PER_PASS = 10  # Albums looked up per pass: a new album at once, the backlog in a few passes
COVERS_RETRY = 7 * 24 * 3600  # An album the catalogue doesn't have is looked up again a week later
COVER_SIZE = 3000  # Pixels asked for: Apple sends its largest up to that
SINGLES = "Singles"  # An artist's folder of loose singles: no album cover, the artist's photo
# An album's cover files, which the official one replaces (Jellyfin takes the first it finds)
COVER_FILE = re.compile(r"(?:cover|folder|front|albumart|album)\.(?:jpe?g|png|webp)", re.IGNORECASE)
# What the catalogue adds to an album's name that the folder's leaves out ("(Deluxe Edition)", " - EP")
EDITION = re.compile(r"\s*[(\[][^)\]]*\b(?:deluxe|edition|remaster(?:ed)?|expanded|anniversary|bonus|explicit|clean|"
                     r"reissue)\b[^)\]]*[)\]]", re.IGNORECASE)
RELEASE_KIND = re.compile(r"\s+-\s+(?:EP|Single)$", re.IGNORECASE)
FEATURING = re.compile(r"\s*[(\[](?:feat\.?|ft\.?|featuring|with) [^)\]]*[)\]]", re.IGNORECASE)

ITEM_TYPES = "Movie,Series,Season,Episode,Video,MusicVideo,BoxSet"
PLAYABLE = {"Movie", "Episode", "Video", "MusicVideo"}
PROVIDERS = {  # Order: which ID names an item in the mirror
    "Movie": ("Tmdb", "Imdb", "Tvdb"),
    "Series": ("Tvdb", "Tmdb", "Imdb"),
    "Video": ("Tmdb", "Imdb"),
    "MusicVideo": ("Imdb",),
}
IMAGE_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
                    "image/gif": "gif", "image/svg+xml": "svg", "image/bmp": "bmp"}
MIME_TYPES = {ext: mime for mime, ext in IMAGE_EXTENSIONS.items()}

log = logging.getLogger("jellyfin-mirror")


# --- Files ---

def mirror_dir() -> Path:
    return MIRROR_DIR


def read_settings() -> dict | None:
    """The repository's settings (config/app/Jellyfin/settings/), None if not installed."""
    try:
        settings = tomllib.loads((SETTINGS_DIR / "settings.toml").read_text(encoding="utf-8"))
        settings["css"] = (SETTINGS_DIR / "custom.css").read_text(encoding="utf-8")
    except OSError:
        return None
    return settings


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    """Write only when the content changed (no Proton Drive upload for nothing), atomically."""
    text = json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    write_bytes(path, text.encode("utf-8"))


def write_bytes(path: Path, data: bytes) -> bool:
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return True


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def empty_state() -> dict:
    return {"version": 1, "libraries": {}, "collections": {}, "items": {}}


# --- Item keys ---

def provider_keys(kind: str, item_type: str, ids: dict) -> list[str]:
    """'movie:tmdb=603', 'movie:imdb=tt0133093', ... in PROVIDERS order."""
    ids = {k.lower(): v for k, v in (ids or {}).items() if v}
    return [f"{kind}:{p.lower()}={ids[p.lower()]}" for p in PROVIDERS.get(item_type, ()) if p.lower() in ids]


def relative_path(path: str | None, libraries: dict[str, list[str]]) -> str | None:
    """'Animated English Movie/Toy Story.mkv': the item's path under its library's folder."""
    if not path:
        return None
    for name, locations in libraries.items():
        for location in locations:
            prefix = location.rstrip("/") + "/"
            if path.startswith(prefix):
                return f"{name}/{path[len(prefix):]}"
    return None


def kind_of(item_type: str) -> str:
    """The first part of a key: 'movie', 'series', 'video' (other playable items)."""
    return {"Movie": "movie", "Series": "series"}.get(item_type, "video")


def safe_component(name: str) -> str:
    return name.replace("/", "_") or "_"


def episode_suffix(item: dict) -> str | None:
    season, episode = item.get("ParentIndexNumber"), item.get("IndexNumber")
    if item["Type"] == "Season":
        return None if episode is None else f"S{episode:02d}"
    if season is None or episode is None:
        return None
    last = item.get("IndexNumberEnd")
    return f"S{season:02d}E{episode:02d}" + (f"-E{last:02d}" if last and last != episode else "")


class Index:
    """Finds a mirror entry from any of an item's keys (its IDs, or its path)."""

    def __init__(self, items: dict):
        self.aliases: dict[str, str] = {}
        for key, entry in items.items():
            self.add(key, entry)

    def add(self, key: str, entry: dict) -> None:
        self.aliases.setdefault(key, key)
        item_type = entry.get("type", "")
        for alias in provider_keys(kind_of(item_type), item_type, entry.get("ids", {})):
            self.aliases.setdefault(alias, key)
        if entry.get("path"):
            self.aliases.setdefault(f"path:{entry['path']}", key)

    def resolve(self, candidates: list[str]) -> list[str]:
        """The candidates as mirror keys (an alias becomes the entry it names), in order."""
        return list(dict.fromkeys(self.aliases.get(c, c) for c in candidates))


def pick_key(candidates: list[str], index: Index, claimed: dict[str, str], previous: str | None) -> str | None:
    """An item's mirror key: the one it had if it still fits, else the first of its keys
    no other item has (two files of one episode or film: the second one by its path)."""
    keys = index.resolve(candidates)
    if previous in keys and previous not in claimed:
        return previous
    return next((k for k in keys if k not in claimed), None)


def item_candidates(item: dict, series_keys: dict[str, str], libraries: dict[str, list[str]]) -> list[str]:
    """Every key an item could be saved under, its own (primary) one first."""
    t = item["Type"]
    rel = relative_path(item.get("Path"), libraries)
    path_key = [f"path:{rel}"] if rel else []
    if t == "BoxSet":
        return [f"collection:{safe_component(item['Name'])}"]
    if t in ("Season", "Episode"):
        series = series_keys.get(item.get("SeriesId") or "")
        suffix = episode_suffix(item)
        own = [f"{series}/{suffix}"] if series and suffix else []
        return own + path_key
    return provider_keys(kind_of(t), t, item.get("ProviderIds")) + path_key


def entry_from_item(item: dict, rel: str | None, previous: dict) -> dict:
    """The mirror entry of an item: what Jellyfin shows (art is filled in separately)."""
    data = item.get("UserData") or {}
    name = item.get("Name", "")
    if item["Type"] == "Episode":
        name = f"{item.get('SeriesName', '')} {episode_suffix(item) or ''} {name}".strip()
    entry = {"name": name, "type": item["Type"]}
    ids = {k: v for k, v in (item.get("ProviderIds") or {}).items() if v}
    if ids:
        entry["ids"] = ids
    if rel:
        entry["path"] = rel
    if data.get("IsFavorite"):
        entry["favorite"] = True
    if item["Type"] in PLAYABLE:
        if data.get("Played"):
            entry["played"] = True
        if data.get("PlayCount"):
            entry["play_count"] = data["PlayCount"]
        if data.get("PlaybackPositionTicks"):
            entry["position"] = data["PlaybackPositionTicks"]
        if data.get("LastPlayedDate"):
            entry["last_played"] = data["LastPlayedDate"]
    if previous.get("art"):
        entry["art"] = previous["art"]
    return entry


def user_data_from_entry(entry: dict, item_type: str) -> dict:
    data = {"IsFavorite": bool(entry.get("favorite"))}
    if item_type in PLAYABLE:
        data.update({
            "Played": bool(entry.get("played")),
            "PlayCount": entry.get("play_count", 0),
            "PlaybackPositionTicks": entry.get("position", 0),
        })
        if entry.get("last_played"):
            data["LastPlayedDate"] = entry["last_played"]
    return data


def merge_members(previous: list[str], present: list[str], in_library: set[str]) -> list[str]:
    """A collection's members: those Jellyfin shows in it, plus earlier members whose
    media isn't in the library at the moment (they come back with it)."""
    return sorted(set(present) | {k for k in previous if k not in in_library})


def image_names(item: dict) -> dict[str, tuple[str, int, str]]:
    """{'Primary': ('Primary', 0, tag), 'Backdrop_1': ('Backdrop', 1, tag), ...}"""
    names = {t: (t, 0, tag) for t, tag in (item.get("ImageTags") or {}).items()}
    for i, tag in enumerate(item.get("BackdropImageTags") or []):
        names[f"Backdrop_{i}" if i else "Backdrop"] = ("Backdrop", i, tag)
    return names


def split_image_name(file_name: str) -> tuple[str, int]:
    stem = file_name.rsplit(".", 1)[0]
    image_type, _, index = stem.partition("_")
    return image_type, int(index) if index else 0


# --- Jellyfin's API ---

def server_url() -> str:
    """Jellyfin's address with its Base URL (network.xml), the secret path of
    its proxy (config/app/Jellyfin/jellyfin_proxy.Caddyfile): without it, Jellyfin
    redirects, and a redirected POST arrives as a GET."""
    try:
        base = ElementTree.parse(CONFIG_DIR / "network.xml").findtext("BaseUrl") or ""
    except (OSError, ElementTree.ParseError):
        base = ""
    base = base.strip().strip("/")
    return f"{SERVER}/{base}" if base else SERVER


class Api:
    def __init__(self, key: str):
        self.key = key

    def request(self, method: str, path: str, params: dict | None = None, body=None,
                content_type: str = "application/json", raw: bool = False):
        url = server_url() + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f'MediaBrowser Token="{self.key}"',
            "Content-Type": content_type,
        })
        with urllib.request.urlopen(req, timeout=120) as r:
            payload = r.read()
            if raw:
                return payload, r.headers.get("Content-Type", "").split(";")[0]
            return json.loads(payload) if payload else None

    def get(self, path: str, **params):
        return self.request("GET", path, params)

    def post(self, path: str, body=None, **params):
        return self.request("POST", path, params, body)


def lrclib_lyrics(item: dict):
    """(text, synced), "instrumental", or None when lrclib.net doesn't know the track. Asked
    by the track's own first artist, then its album artist (the artist folder: another
    artist's single there is theirs), by its title, then without its "(feat. ...)": first
    lrclib.net's exact match (with album and length), then a search for one of about the same
    length. OSError when it refuses or can't be reached."""
    artists = list(dict.fromkeys(a for a in (next(iter(item.get("Artists") or []), ""), item.get("AlbumArtist")) if a))
    titles = list(dict.fromkeys(t for t in (item["Name"], FEATURING.sub("", item["Name"]).strip()) if t))
    duration = round((item.get("RunTimeTicks") or 0) / 10_000_000)
    candidates = []
    for artist in artists or [""]:
        for title in titles:
            exact = lrclib_get("get", artist_name=artist, track_name=title, album_name=item.get("Album") or "",
                               duration=duration)
            candidates = [exact] if exact else [
                r for r in lrclib_get("search", artist_name=artist, track_name=title) or []
                if abs((r.get("duration") or 0) - duration) <= LYRICS_DURATION_SLACK]
            if candidates:
                break
            time.sleep(LRCLIB_PAUSE)
        if candidates:
            break
    if not candidates:
        return None
    for record in candidates:
        if record.get("syncedLyrics"):
            return record["syncedLyrics"], True
    for record in candidates:
        if record.get("plainLyrics"):
            return record["plainLyrics"], False
    return "instrumental" if any(r.get("instrumental") for r in candidates) else None


def lrclib_get(endpoint: str, **params):
    """lrclib.net's answer, None for a 404 (it doesn't know the track)."""
    url = f"{LRCLIB}/{endpoint}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def normalized(text: str) -> str:
    """A name as compared: accents, case and punctuation left out, "&" as "and"."""
    text = unicodedata.normalize("NFKD", text.replace("&", " and "))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def itunes(endpoint: str, **params) -> list[dict]:
    """The results of one of Apple Music catalogue's queries (search, lookup). OSError when it
    refuses or can't be reached."""
    url = f"{ITUNES}/{endpoint}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=30) as r:
            return json.loads(r.read()).get("results", [])
    finally:
        time.sleep(ITUNES_PAUSE)


def apple_albums(artist: str) -> list[dict]:
    """Every release of the catalogue's artists of that name (several may share it), albums,
    EPs and singles, those they share with others included. Its search by words leaves many
    out; an artist's own list doesn't."""
    want = normalized(artist)
    ids = [r["artistId"] for r in itunes("search", term=artist, entity="musicArtist", limit=10)
           if normalized(r.get("artistName", "")) == want]
    return [r for artist_id in ids for r in itunes("lookup", id=artist_id, entity="album", limit=200)
            if r.get("wrapperType") == "collection"]


def apple_cover(releases: list[dict], album: str, tracks: int) -> str | None:
    """The address of an album's cover among an artist's releases (apple_albums), at its
    largest, or None when none has the folder's name: an exact name first, then one with an
    edition added ("(Deluxe Edition)"), the explicit release before a clean one, the track
    count closest to the folder's."""
    want = normalized(album)
    found = []
    for release in releases:
        title = RELEASE_KIND.sub("", release.get("collectionName", ""))
        exact = normalized(title) == want
        if not release.get("artworkUrl100") or (not exact and normalized(EDITION.sub("", title)) != want):
            continue
        rank = (not exact, release.get("collectionExplicitness") == "cleaned",
                abs((release.get("trackCount") or 0) - tracks))
        found.append((rank, release["artworkUrl100"]))
    if not found:
        return None
    return re.sub(r"/\d+x\d+bb\.", f"/{COVER_SIZE}x{COVER_SIZE}bb.", min(found)[1])


def download(url: str) -> tuple[bytes, str]:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as r:
        return r.read(), r.headers.get("Content-Type", "").split(";")[0]


def folder_artist(path: str | None, roots: list[Path]) -> str | None:
    """The artist folder of a music item's path (<root>/<Artist>/<Album>/...)."""
    if not path:
        return None
    for root in roots:
        try:
            parts = Path(path).relative_to(root).parts
        except ValueError:
            continue
        return parts[0] if len(parts) >= 2 else None
    return None


# --- prepare: before Jellyfin starts ---

def prepare() -> None:
    mirror = mirror_dir()
    if not (CONFIG_DIR / "system.xml").exists() and (mirror / "config").is_dir():
        # A fresh Jellyfin: its settings and plugins from the mirror. The startup
        # wizard still runs to create the login (its password is nowhere else),
        # unless the database came back with it (the desktop's machine state).
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        login = has_login()
        for name in CONFIG_FILES:
            source = mirror / "config" / name
            if source.is_file():
                text = source.read_text(encoding="utf-8")
                if name == "system.xml" and not login:
                    text = re.sub(r"<IsStartupWizardCompleted>true<", "<IsStartupWizardCompleted>false<", text)
                (CONFIG_DIR / name).write_text(text, encoding="utf-8")
        log.info("Restored Jellyfin's settings from %s", mirror / "config")
        if (mirror / "plugins").is_dir() and not (DATA_DIR / "plugins").exists():
            shutil.copytree(mirror / "plugins", DATA_DIR / "plugins")
            log.info("Restored Jellyfin's plugins")
    install_api_key()


def api_key() -> str:
    path = LOCAL_DIR / "api_key"
    try:
        return path.read_text().strip()
    except OSError:
        LOCAL_DIR.mkdir(parents=True, exist_ok=True)
        key = secrets.token_hex(16)
        path.write_text(key + "\n")
        path.chmod(0o600)
        return key


def has_login() -> bool:
    """Jellyfin's database is there with a user in it (Jellyfin is stopped)."""
    if not DATABASE.exists():
        return False
    try:
        db = sqlite3.connect(f"{DATABASE.as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            return db.execute("select 1 from Users limit 1").fetchone() is not None
        finally:
            db.close()
    except sqlite3.Error:
        return False


def install_api_key() -> None:
    """Add this mirror's API key to Jellyfin's database (Jellyfin is stopped)."""
    if not DATABASE.exists():
        return  # First start: Jellyfin creates it; the key goes in at the next start
    key = api_key()
    db = sqlite3.connect(DATABASE, timeout=30)
    try:
        if db.execute("select 1 from ApiKeys where AccessToken=?", (key,)).fetchone():
            return
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        db.execute("insert into ApiKeys (DateCreated, DateLastActivity, Name, AccessToken) values (?, ?, ?, ?)",
                   (now, now, API_KEY_NAME, key))
        db.commit()
        log.info("Gave Jellyfin the mirror's API key")
    except sqlite3.OperationalError as e:
        log.warning("Could not add the API key to Jellyfin's database: %s", e)
    finally:
        db.close()


# --- run: one pass ---

class Pass:
    def __init__(self, api: Api, mirror: Path):
        self.api = api
        self.mirror = mirror
        self.state = read_json(mirror / "state.json", None)
        self.known = read_json(LOCAL_DIR / "known.json", {})
        self.known.setdefault("items", {})        # Jellyfin item id -> mirror key
        self.known.setdefault("collections", {})  # Jellyfin collection id -> name
        self.known.setdefault("libraries", [])
        self.known.setdefault("waiting", {})      # Jellyfin item id -> when it started waiting for its art
        self.tags = read_json(LOCAL_DIR / "image_tags.json", {})  # Jellyfin item id -> {image name: tag}
        self.more = False  # Work left for the next pass (lyrics, covers: a few each)

    def run(self) -> None:
        user = next((u for u in self.api.get("/Users") if u["Name"] == USER), None)
        if user is None:
            log.info("No Jellyfin user %s yet (add it in Dashboard -> Users): waiting", USER)
            return
        self.user = user["Id"]
        settings = read_settings()
        if settings is not None and self.apply_settings(settings, user):
            return  # Jellyfin restarts
        self.sync_libraries()
        scanning = self.library_scan_running()
        items = self.api.get("/Items", userId=self.user, recursive="true", includeItemTypes=ITEM_TYPES,
                             fields="ProviderIds,Path", enableUserData="true", enableImages="true")["Items"]
        self.sync_items(items, restore=not scanning)
        self.sync_collections(items)
        self.sync_config()
        write_json(self.mirror / "state.json", self.state)
        write_json(LOCAL_DIR / "known.json", self.known)
        write_json(LOCAL_DIR / "image_tags.json", self.tags)

    def library_scan_running(self) -> bool:
        """New items only get their IDs from the scan's metadata fetch: match them after it."""
        return any(t.get("Key") == "RefreshLibrary" and t.get("State") != "Idle"
                   for t in self.api.get("/ScheduledTasks"))

    # The repository's settings
    def apply_settings(self, settings: dict, user: dict) -> bool:
        """True when Jellyfin restarts (for a new plugin)."""
        self.apply_css(settings["css"])
        self.apply_hidden_libraries(user, settings.get("user", {}).get("hidden_libraries", []))
        self.apply_library_options(settings.get("library", {}))
        music = settings.get("music", {})
        if music.get("album_artist_from_folder"):
            self.apply_folder_album_artists()
        if music.get("album_name_from_folder"):
            self.apply_folder_album_names()
        if music.get("lyrics_from_lrclib"):
            self.apply_lyrics()
        if music.get("covers_from_apple_music"):
            self.apply_covers()
        if self.apply_plugins([WEBHOOK_PLUGIN, *settings.get("plugins", [])]):
            return True
        self.apply_webhook()
        return False

    def apply_webhook(self) -> None:
        """The Webhook plugin's entries that tell the mirror of Jellyfin's changes (Watch) and
        qBittorrent's speeds of its playbacks (PLAYBACK_WEBHOOK); the plugin's other entries are left
        as they are."""
        plugin = next((p for p in self.api.get("/Plugins") if p["Name"] == WEBHOOK_PLUGIN
                       and p.get("Status") == "Active"), None)
        if plugin is None:
            return  # Not installed yet
        config = self.api.get(f"/Plugins/{plugin['Id']}/Configuration")
        options = config.get("GenericOptions") or []
        ours = [webhook_entry(name, port, types) for name, port, types in
                ((WEBHOOK_NAME, WEBHOOK_PORT, WEBHOOK_TYPES), PLAYBACK_WEBHOOK)]
        current = {o.get("WebhookName"): o for o in options}
        if all(all(current.get(o["WebhookName"], {}).get(k) == v for k, v in o.items()) for o in ours):
            return
        log.info("Setting up Jellyfin's webhooks to the mirror and qBittorrent's speeds")
        names = {o["WebhookName"] for o in ours}
        others = [o for o in options if o.get("WebhookName") not in names]
        self.api.post(f"/Plugins/{plugin['Id']}/Configuration", {**config, "GenericOptions": [*others, *ours]})

    def apply_css(self, css: str) -> None:
        branding = self.api.get("/System/Configuration/branding")
        if (branding.get("CustomCss") or "").strip() == css.strip():
            return
        log.info("Putting back the custom CSS")
        self.api.post("/System/Configuration/branding", {**branding, "CustomCss": css.strip()})

    def apply_hidden_libraries(self, user: dict, names: list[str]) -> None:
        """A view once hidden is no longer listed, so its ID is remembered: a name taken
        off the list shows it again. A view hidden by hand stays hidden."""
        config = user["Configuration"]
        excludes = list(config.get("MyMediaExcludes") or [])
        hidden = self.known.setdefault("hidden_views", {})  # View ID -> name, hidden for settings.toml
        for view_id, name in list(hidden.items()):
            if name not in names:
                del hidden[view_id]
                if view_id in excludes:
                    excludes.remove(view_id)
        for view in self.api.get("/UserViews", userId=self.user)["Items"]:
            if view["Name"] in names:
                hidden[view["Id"]] = view["Name"]
                if view["Id"] not in excludes:
                    excludes.append(view["Id"])
        if excludes != list(config.get("MyMediaExcludes") or []):
            log.info("Hiding the libraries %s from %s", sorted(set(hidden.values())), USER)
            self.api.post("/Users/Configuration", {**config, "MyMediaExcludes": excludes}, userId=self.user)

    def apply_library_options(self, wanted: dict[str, dict]) -> None:
        for folder in self.api.get("/Library/VirtualFolders"):
            settings = wanted.get(folder["Name"])
            options = folder.get("LibraryOptions") or {}
            if not settings or all(options.get(k) == v for k, v in settings.items()):
                continue
            log.info("Putting back the settings of the library %s", folder["Name"])
            self.api.post("/Library/VirtualFolders/LibraryOptions",
                          {"Id": folder["ItemId"], "LibraryOptions": {**options, **settings}})

    def apply_folder_album_artists(self) -> None:
        """Each music album's and track's album artist: the folder it is in, under one of the
        music libraries' folders. Locked, so that a scan doesn't read the tags' back."""
        roots = self.music_roots()
        if not roots:
            return
        items = self.api.get("/Items", userId=self.user, recursive="true", includeItemTypes="MusicAlbum,Audio",
                             fields="Path")["Items"]
        for item in items:
            artist = folder_artist(item.get("Path"), roots)
            if artist is None or [a["Name"] for a in item.get("AlbumArtists") or []] == [artist]:
                continue
            full = self.api.get(f"/Items/{item['Id']}", userId=self.user)
            log.info("Album artist of %s: %s", item.get("Path"), artist)
            self.api.post(f"/Items/{item['Id']}", {**full, "AlbumArtists": [{"Name": artist}], "LockData": True})

    def music_roots(self) -> list[Path]:
        return [Path(location) for f in self.api.get("/Library/VirtualFolders") if f.get("CollectionType") == "music"
                for location in f.get("Locations", [])]

    def apply_folder_album_names(self) -> None:
        """Each music album's name: its folder's, whatever the tracks' tags say (a Singles folder's
        tracks each name their own single). Locked, so that a scan doesn't read the tags' back."""
        roots = self.music_roots()
        for album in self.api.get("/Items", userId=self.user, recursive="true", includeItemTypes="MusicAlbum",
                                  fields="Path")["Items"]:
            if folder_artist(album.get("Path"), roots) is None:
                continue
            name = Path(album["Path"]).name
            if album["Name"] == name:
                continue
            full = self.api.get(f"/Items/{album['Id']}", userId=self.user)
            log.info("Album name of %s: %s", album["Path"], name)
            self.api.post(f"/Items/{album['Id']}", {**full, "Name": name, "LockData": True})

    def apply_covers(self) -> None:
        """Each music album's official cover, from Apple Music's catalogue (a Singles folder's: the
        artist's photo, Jellyfin's or one its providers list), written into its folder as cover.<ext>, its other cover
        files deleted, then the album refreshed to show it. A few albums per pass, slowly. Once an
        album has its official cover it is left alone, even if the file is changed by hand; one
        the catalogue doesn't have keeps its cover and is looked up again a week later."""
        roots = self.music_roots()
        done = read_json(LOCAL_DIR / "covers.json", {})  # Album folder -> {"at": time, "result": official|missing}
        self.releases: dict[str, list[dict]] = {}
        now = time.time()
        budget = COVERS_PER_PASS
        for album in self.api.get("/Items", userId=self.user, recursive="true", includeItemTypes="MusicAlbum",
                                  fields="Path,ChildCount")["Items"]:
            artist = folder_artist(album.get("Path"), roots)
            folder = Path(album.get("Path") or "")
            seen = done.get(str(folder))
            if artist is None or not folder.is_dir() or (seen and (seen["result"] == "official" or now - seen["at"] < COVERS_RETRY)):
                continue
            if budget == 0:
                self.more = True  # The rest in the next pass, at once
                break
            budget -= 1
            try:
                found = self.artist_photo(artist) if folder.name == SINGLES else self.official_cover(artist, folder.name, album)
            except OSError as error:  # Refused or unreachable: the next pass tries again
                log.info("Covers: %s, waiting for the next pass", error)
                break
            if found is None:
                done[str(folder)] = {"at": now, "result": "missing"}
                log.info("No official cover for %s: it keeps its own", folder)
                continue
            data, mime = found
            name = f"cover.{IMAGE_EXTENSIONS.get(mime, 'jpg')}"
            for old in folder.iterdir():
                if old.name != name and COVER_FILE.fullmatch(old.name) and old.is_file():
                    old.unlink()
            write_bytes(folder / name, data)
            self.api.post(f"/Items/{album['Id']}/Refresh", {}, metadataRefreshMode="Default",
                          imageRefreshMode="FullRefresh", replaceAllImages="true")
            done[str(folder)] = {"at": now, "result": "official"}
            log.info("Official cover for %s", folder)
        write_json(LOCAL_DIR / "covers.json", done)

    def official_cover(self, artist: str, album: str, item: dict) -> tuple[bytes, str] | None:
        releases = self.releases.get(artist)
        if releases is None:  # One lookup per artist and pass
            releases = self.releases[artist] = apple_albums(artist)
        url = apple_cover(releases, album, item.get("ChildCount") or 0)
        return download(url) if url else None

    def artist_photo(self, artist: str) -> tuple[bytes, str] | None:
        try:
            found = self.api.get(f"/Artists/{urllib.parse.quote(artist, safe='')}", userId=self.user)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
        if not (found.get("ImageTags") or {}).get("Primary"):
            # Jellyfin lists the photos its providers have (TheAudioDB) without fetching one for an
            # artist made from the album artists: the first is downloaded
            listed = self.api.get(f"/Items/{found['Id']}/RemoteImages", type="Primary").get("Images") or []
            if not listed:
                return None
            self.api.post(f"/Items/{found['Id']}/RemoteImages/Download", None, type="Primary", imageUrl=listed[0]["Url"])
        return self.api.request("GET", f"/Items/{found['Id']}/Images/Primary/0", raw=True)

    def apply_lyrics(self) -> None:
        """Lyrics from lrclib.net for the music tracks that have none, synced ones first, a
        few at a time and slowly (lrclib.net refuses bursts, which is what made Jellyfin's own
        plugin give up on most). Jellyfin saves them in its metadata folder, then a refresh of
        the track shows them. A track lrclib.net doesn't know is asked again a week later; an
        instrumental never."""
        tried = read_json(LOCAL_DIR / "lyrics.json", {})  # Item ID -> {"at": time, "result": missing|instrumental}
        now = time.time()
        budget = LYRICS_PER_PASS
        for item in self.api.get("/Items", userId=self.user, recursive="true", includeItemTypes="Audio",
                                 fields="Path")["Items"]:
            seen = tried.get(item["Id"])
            if item.get("HasLyrics") or (seen and (seen["result"] == "instrumental" or now - seen["at"] < LYRICS_RETRY)):
                continue
            if budget == 0:
                self.more = True  # The rest in the next pass, at once
                break
            budget -= 1
            try:
                found = lrclib_lyrics(item)
            except OSError as error:  # Refused or unreachable: the next pass tries again
                log.info("lrclib.net: %s, waiting for the next pass", error)
                break
            finally:
                time.sleep(LRCLIB_PAUSE)
            if found is None or found == "instrumental":
                tried[item["Id"]] = {"at": now, "result": found or "missing"}
                continue
            text, synced = found
            name = Path(item.get("Path") or item["Name"]).stem + (".lrc" if synced else ".txt")
            self.api.request("POST", f"/Audio/{item['Id']}/Lyrics", {"fileName": name}, text.encode(),
                             content_type="text/plain")
            self.api.post(f"/Items/{item['Id']}/Refresh", {}, metadataRefreshMode="Default", imageRefreshMode="None")
            tried.pop(item["Id"], None)
            log.info("Lyrics (%s) for %s", "synced" if synced else "plain", item.get("Path"))
        write_json(LOCAL_DIR / "lyrics.json", tried)

    def apply_plugins(self, names: list[str]) -> bool:
        """A missing plugin is installed; once Jellyfin has it, listed as waiting for a
        restart, Jellyfin restarts (not before: the download takes a while)."""
        plugins = {p["Name"]: p for p in self.api.get("/Plugins")}
        if any(plugins[n].get("Status") == "Restart" for n in names if n in plugins):
            return restart_jellyfin("so that it loads its new plugins")
        missing = [n for n in names if n not in plugins]
        if not missing:
            return False
        packages = {p["name"]: p for p in self.api.get("/Packages")}
        for name in missing:
            package = packages.get(name)
            if not package or not package.get("versions"):
                log.warning("The plugin %s is not in Jellyfin's catalog", name)
                continue
            version = package["versions"][0]
            log.info("Installing the plugin %s %s", name, version["version"])
            self.api.post(f"/Packages/Installed/{urllib.parse.quote(name)}", {}, assemblyGuid=package["guid"],
                          version=version["version"], repositoryUrl=version["repositoryUrl"])
        return False

    # Libraries
    def sync_libraries(self) -> None:
        current = {f["Name"]: f for f in self.api.get("/Library/VirtualFolders") if f.get("CollectionType") != "boxsets"}
        saved = self.state["libraries"]
        for name, lib in list(saved.items()):
            if name in current:
                continue
            if name in self.known["libraries"]:
                del saved[name]  # Removed in Jellyfin
                continue
            log.info("Adding the library %s", name)
            self.add_library(name, lib)
            current[name] = {"Name": name, "CollectionType": lib.get("type"), "Locations": lib["paths"],
                             "LibraryOptions": lib.get("options", {})}
        for name, f in current.items():
            saved[name] = {"type": f.get("CollectionType"), "paths": f.get("Locations", []),
                           "options": f.get("LibraryOptions", {})}
        self.known["libraries"] = sorted(current)
        self.locations = {name: f.get("Locations", []) for name, f in current.items()}

    def add_library(self, name: str, lib: dict) -> None:
        query = urllib.parse.urlencode([("name", name), ("collectionType", lib.get("type") or ""),
                                        ("refreshLibrary", "true")] + [("paths", p) for p in lib["paths"]])
        self.api.request("POST", f"/Library/VirtualFolders?{query}", body={"LibraryOptions": lib.get("options", {})})

    # Items
    def sync_items(self, items: list[dict], restore: bool) -> None:
        saved = self.state["items"]
        index = Index(saved)
        before = set(saved)  # Only entries from before this pass are restored from
        series_keys: dict[str, str] = {}
        claimed: dict[str, str] = {}  # Mirror key -> the Jellyfin id it stands for (one each)
        self.item_keys: dict[str, str] = {}  # Jellyfin id -> mirror key, for every item shown
        self.restored: list[tuple[str, str]] = []  # (Jellyfin id, key) matched this pass
        order = {"Movie": 0, "Series": 0, "Video": 0, "MusicVideo": 0, "BoxSet": 0, "Season": 1, "Episode": 2}
        known = self.known["items"]
        # Parents first (an episode's key is its series'); known items keep their key first
        for item in sorted(items, key=lambda i: (order.get(i["Type"], 3), i["Id"] not in known)):
            jid = item["Id"]
            candidates = item_candidates(item, series_keys, self.locations)
            key = pick_key(candidates, index, claimed, known.get(jid))
            if key is None:
                continue  # No IDs nor path, or every key it could have is another item's
            claimed[key] = jid
            if item["Type"] == "Series":
                series_keys[jid] = key
            if jid not in known:
                if not restore:
                    continue
                if key in before:
                    if not self.restore_item(item, key, saved[key]):
                        continue  # Its art hasn't arrived through Proton Drive yet
                    known[jid] = key
                    self.restored.append((jid, key))
                    self.item_keys[jid] = key
                    continue  # `item` is from before the restore: exported from the next pass
                known[jid] = key
            elif known[jid] != key:
                old, known[jid] = known[jid], key
                if old not in known.values():  # Else the old key is still another item's
                    self.rename_entry(old, key)
            self.item_keys[jid] = key
            rel = relative_path(item.get("Path"), self.locations)
            saved[key] = entry_from_item(item, rel, saved.get(key, {}))
            index.add(key, saved[key])
            self.export_art(item, key, saved[key])
        shown = {i["Id"] for i in items}
        for jid in [j for j in self.known["items"] if j not in shown]:
            del self.known["items"][jid]  # Gone from Jellyfin: its entry stays, for when it comes back
            self.tags.pop(jid, None)

    def restore_item(self, item: dict, key: str, entry: dict) -> bool:
        jid = item["Id"]
        art = entry.get("art", {})
        files = {name: self.art_dir(key) / name for name in art}
        ready = all(files[name].is_file() and sha1(files[name].read_bytes()) == digest
                    for name, digest in art.items())
        if not ready:
            started = self.known["waiting"].setdefault(jid, time.time())
            if time.time() - started < ART_WAIT:
                return False
            log.warning("%s: art still missing after a day, restoring without it", key)
        self.known["waiting"].pop(jid, None)
        log.info("Restoring %s", entry.get("name", key))
        self.api.post(f"/UserItems/{jid}/UserData", user_data_from_entry(entry, item["Type"]), userId=self.user)
        for name, path in files.items():
            if not path.is_file():
                continue
            image_type, index = split_image_name(name)
            mime = MIME_TYPES.get(path.suffix.lstrip(".").lower(), "image/jpeg")
            suffix = f"/{index}" if index else ""
            self.api.request("POST", f"/Items/{jid}/Images/{image_type}{suffix}",
                             body=base64.b64encode(path.read_bytes()), content_type=mime)
        return True

    def rename_entry(self, old: str, new: str) -> None:
        """An item got other IDs (identified later): its entry and art follow."""
        saved = self.state["items"]
        if old in saved and new not in saved:
            saved[new] = saved.pop(old)
            if self.art_dir(old).is_dir() and not self.art_dir(new).exists():
                self.art_dir(new).parent.mkdir(parents=True, exist_ok=True)
                self.art_dir(old).rename(self.art_dir(new))
        for members in self.state["collections"].values():
            if old in members:
                members[members.index(old)] = new

    def art_dir(self, key: str) -> Path:
        kind, _, rest = key.partition(":")
        return self.mirror / "art" / kind / rest

    def export_art(self, item: dict, key: str, entry: dict) -> None:
        jid = item["Id"]
        names = image_names(item)
        tags = self.tags.setdefault(jid, {})
        art = dict(entry.get("art", {}))
        directory = self.art_dir(key)
        for name, (image_type, index, tag) in names.items():
            have = [f for f in art if f.rsplit(".", 1)[0] == name]
            if tags.get(name) == tag and have and (directory / have[0]).is_file():
                continue
            try:
                data, mime = self.api.request("GET", f"/Items/{jid}/Images/{image_type}/{index}", raw=True)
            except urllib.error.HTTPError as e:
                log.warning("%s: %s image unavailable (%s)", key, name, e.code)
                continue
            file_name = f"{name}.{IMAGE_EXTENSIONS.get(mime, 'jpg')}"
            for old in have:
                if old != file_name:
                    (directory / old).unlink(missing_ok=True)
                    art.pop(old, None)
            write_bytes(directory / file_name, data)
            art[file_name] = sha1(data)
            tags[name] = tag
        for file_name in [f for f in art if f.rsplit(".", 1)[0] not in names]:
            (directory / file_name).unlink(missing_ok=True)  # Removed in Jellyfin
            del art[file_name]
        for name in [n for n in tags if n not in names]:
            del tags[name]
        if art:
            entry["art"] = art
        else:
            entry.pop("art", None)

    # Collections
    def sync_collections(self, items: list[dict]) -> None:
        saved = self.state["collections"]
        boxsets = {i["Id"]: i for i in items if i["Type"] == "BoxSet"}
        by_key = {key: jid for jid, key in self.item_keys.items()}
        in_library = set(by_key)
        # Collections deleted in Jellyfin
        for jid, name in list(self.known["collections"].items()):
            if jid not in boxsets:
                saved.pop(name, None)
                self.state["items"].pop(f"collection:{name}", None)
                del self.known["collections"][jid]
        names = {safe_component(b["Name"]): jid for jid, b in boxsets.items()}
        # Items matched this pass go back into their collections
        restored_keys = {key for _, key in self.restored}
        for name, members in saved.items():
            wanted = [by_key[k] for k in members if k in by_key
                      and (k in restored_keys or names.get(name) not in self.known["collections"])]
            if not wanted:
                continue
            if name not in names:
                log.info("Creating the collection %s", name)
                names[name] = self.api.post("/Collections", name=name, ids=",".join(wanted))["Id"]
            else:
                self.api.post(f"/Collections/{names[name]}/Items", ids=",".join(wanted))
        # What Jellyfin shows
        for name, jid in names.items():
            if jid not in boxsets and jid not in self.known["collections"]:
                continue  # Created just now: listed from the next pass
            children = self.api.get("/Items", userId=self.user, parentId=jid, fields="ProviderIds,Path")["Items"]
            present = [self.item_keys[c["Id"]] for c in children if c["Id"] in self.item_keys]
            saved[name] = merge_members(saved.get(name, []), present, in_library)
            self.known["collections"][jid] = name

    # Settings
    def sync_config(self) -> None:
        for name in CONFIG_FILES:
            try:
                write_bytes(self.mirror / "config" / name, (CONFIG_DIR / name).read_bytes())
            except OSError:
                pass
        plugins = DATA_DIR / "plugins"
        if plugins.is_dir():
            seen = set()
            for path in plugins.rglob("*"):
                if path.is_file():
                    rel = path.relative_to(plugins)
                    seen.add(rel)
                    write_bytes(self.mirror / "plugins" / rel, path.read_bytes())
            target = self.mirror / "plugins"
            for path in sorted(target.rglob("*"), reverse=True):
                rel = path.relative_to(target)
                if path.is_file() and rel not in seen:
                    path.unlink()
                elif path.is_dir() and not any(path.iterdir()):
                    path.rmdir()


# --- run: the loop ---

def wizard_completed() -> bool:
    try:
        return "<IsStartupWizardCompleted>true<" in (CONFIG_DIR / "system.xml").read_text(encoding="utf-8")
    except OSError:
        return False


def restart_for_key() -> None:
    """Jellyfin doesn't know the key yet (fresh machine, just set up): restart it,
    the launcher then adds the key while it is stopped."""
    restart_jellyfin("so that it loads the mirror's API key")


def restart_jellyfin(reason: str) -> bool:
    """At most once an hour, so that a restart that doesn't help isn't repeated every pass.
    True when it restarts."""
    stamp = LOCAL_DIR / "restarted_at"
    try:
        if time.time() - float(stamp.read_text()) < RESTART_EVERY:
            return False
    except (OSError, ValueError):
        pass
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    stamp.write_text(str(time.time()))
    log.info("Restarting Jellyfin %s", reason)
    subprocess.run(["systemctl", "--user", "restart", SERVICE], check=False)
    return True


def one_pass() -> "Pass | None":
    """One pass; None when there was none (no mirror yet, Jellyfin not up or without the key)."""
    mirror = mirror_dir()
    if not (mirror / "state.json").is_file():
        log.info("No %s (Proton Drive not synced yet, or `init` never run): waiting", mirror / "state.json")
        return None
    api = Api(api_key())
    try:
        api.get("/System/Info")
    except urllib.error.HTTPError as e:
        if e.code == 401 and wizard_completed():
            restart_for_key()
        return None
    except OSError:
        return None  # Jellyfin not up (yet): its journal says when it is
    done = Pass(api, mirror)
    done.run()
    return done


# --- run: what wakes it ---

IN_MODIFY, IN_CLOSE_WRITE, IN_MOVED_FROM, IN_MOVED_TO, IN_CREATE, IN_DELETE = 0x2, 0x8, 0x40, 0x80, 0x100, 0x200
IN_Q_OVERFLOW, IN_IGNORED, IN_ONLYDIR, IN_ISDIR = 0x4000, 0x8000, 0x1000000, 0x40000000
MUSIC_EVENTS = IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE | IN_ONLYDIR
_INOTIFY_EVENT = struct.Struct("iIII")


def webhook_entry(name: str, port: int, types: list[str]) -> dict:
    """A Webhook plugin's entry posting these notifications, every property, about every kind of item,
    to this port on this machine."""
    return {"WebhookName": name, "WebhookUri": f"http://127.0.0.1:{port}/", "NotificationTypes": types,
            "EnableWebhook": True, "SendAllProperties": True, "SkipEmptyMessageBody": False,
            "TrimWhitespace": False, "Template": "", "UserFilter": [], "Headers": [], "Fields": [],
            **{f"Enable{kind}": True for kind in ("Movies", "Episodes", "Series", "Seasons", "Albums", "Songs",
                                                   "Videos")}}


def webhook_wakes(payload: dict) -> str | None:
    """Why a post of Jellyfin's Webhook plugin wakes the mirror, None when it doesn't: a
    playback's progress, saved every few seconds while something plays, is no change to
    keep (its stop is)."""
    kind = payload.get("NotificationType")
    if not kind or (kind == "UserDataSaved" and payload.get("SaveReason") == "PlaybackProgress"):
        return None
    return f"{kind} {payload.get('Name') or ''}".strip()


class Watch:
    """What wakes the mirror: Jellyfin's webhook posts, its journal, files changed, each
    noted with why (wake); the run loop waits for them (wait). Threads, one per source."""

    def __init__(self) -> None:
        self.changed = threading.Condition()
        self.reasons: list[tuple[str, Path | None]] = []  # Why, and the file changed if a file
        self.follow_up: float | None = None  # When an item added is looked at again
        self.music_scan: float | None = None  # When the music libraries are scanned for a file arrived
        self.music_scanned = -MUSIC_EVERY  # When they last were
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.inotify = self.libc.inotify_init1(os.O_CLOEXEC)
        self.watched: dict[int, Path] = {}
        self.music_inotify = self.libc.inotify_init1(os.O_CLOEXEC)
        self.music_watched: dict[int, Path] = {}  # Every folder of the music libraries
        self.music_lock = threading.Lock()  # music_watched: changed by the run loop and the reader
        self.own: dict[Path, str] = {}  # A file the mirror wrote -> its content's digest then

    def note_own(self, files: list[Path]) -> None:
        """These files as the mirror left them: their change by the mirror itself wakes nothing."""
        for path in files:
            try:
                self.own[path] = sha1(path.read_bytes())
            except OSError:
                self.own.pop(path, None)

    def is_own(self, path: Path) -> bool:
        try:
            return path in self.own and sha1(path.read_bytes()) == self.own[path]
        except OSError:
            return False

    def wake(self, reason: str, path: Path | None = None) -> None:
        with self.changed:
            self.reasons.append((reason, path))
            if reason.startswith("ItemAdded") and self.follow_up is None:
                self.follow_up = time.monotonic() + FOLLOW_UP
            self.changed.notify_all()

    def music_arrived(self) -> None:
        """A file arrived in (or left) a music library: its scan, unless one is due already."""
        with self.changed:
            if self.music_scan is None:
                self.music_scan = max(time.monotonic() + MUSIC_DELAY, self.music_scanned + MUSIC_EVERY)
                self.changed.notify_all()

    def wait(self, timeout: float = DAILY, settle: float = SETTLE, settle_max: float = SETTLE_MAX) -> list[str]:
        """The reasons to pass, once they have settled; ["music"] when the music libraries are to
        be scanned, ["daily"] or ["follow-up"] when nothing came before then."""
        with self.changed:
            deadline = time.monotonic() + timeout
            while True:
                while not self.reasons:
                    if self.music_scan is not None and time.monotonic() >= self.music_scan:
                        self.music_scan, self.music_scanned = None, time.monotonic()
                        return ["music"]
                    due = min(t for t in (deadline, self.follow_up, self.music_scan) if t is not None)
                    if time.monotonic() >= due:
                        if self.follow_up is not None and time.monotonic() >= self.follow_up:
                            self.follow_up = None
                            return ["follow-up"]
                        return ["daily"]
                    self.changed.wait(due - time.monotonic())
                first, count = time.monotonic(), -1
                while count != len(self.reasons) and time.monotonic() - first < settle_max:
                    count = len(self.reasons)
                    self.changed.wait(min(settle, settle_max - (time.monotonic() - first)))
                found, self.reasons = self.reasons, []
                # Looked at now, the pass that wrote them over: the mirror's own files are no change
                reasons = [reason for reason, path in found if path is None or not self.is_own(path)]
                if reasons:
                    return list(dict.fromkeys(reasons))  # A file written: created, then closed

    # Jellyfin's Webhook plugin
    def serve_webhook(self, port: int = WEBHOOK_PORT) -> ThreadingHTTPServer:
        watch = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(204)
                self.end_headers()
                try:
                    reason = webhook_wakes(json.loads(body))
                except ValueError:
                    return
                if reason:
                    watch.wake(reason)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    # Jellyfin's journal
    def follow_journal(self, command: list[str] | None = None) -> None:
        command = command or ["journalctl", "--user", "--unit", SERVICE, "--follow", "--lines", "0", "--output", "cat"]
        journal = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, errors="replace")

        def read():
            for line in journal.stdout:
                found = JOURNAL_WAKE.search(line)
                if found:
                    self.wake(found.group(0))
        threading.Thread(target=read, daemon=True).start()

    # Files
    def watch_files(self, folders: list[Path]) -> None:
        """Watch these folders (those not there: their nearest parent there), and these only."""
        wanted = set()
        for folder in folders:
            while not folder.is_dir() and folder != folder.parent:
                folder = folder.parent
            wanted.add(folder)
        for wd, folder in list(self.watched.items()):
            if folder not in wanted:
                self.libc.inotify_rm_watch(self.inotify, wd)
                del self.watched[wd]
        for folder in wanted - set(self.watched.values()):
            wd = self.libc.inotify_add_watch(self.inotify, os.fsencode(folder),
                                             IN_CLOSE_WRITE | IN_MOVED_TO | IN_CREATE | IN_DELETE)
            if wd >= 0:
                self.watched[wd] = folder

    def follow_files(self) -> None:
        def read():
            while True:
                select.select([self.inotify], [], [])
                data, offset = os.read(self.inotify, 65536), 0
                while offset + _INOTIFY_EVENT.size <= len(data):
                    wd, mask, _cookie, length = _INOTIFY_EVENT.unpack_from(data, offset)
                    offset += _INOTIFY_EVENT.size
                    name = os.fsdecode(data[offset:offset + length].rstrip(b"\0"))
                    offset += length
                    path = self.watched.get(wd, Path("?")) / name
                    if mask & IN_Q_OVERFLOW or not name.startswith((".", "~")):  # Not a file being written
                        self.wake(f"file {path}", path)
        threading.Thread(target=read, daemon=True).start()


    # The music libraries' files
    def watch_music(self, roots: list[Path]) -> None:
        """Watch every folder under these (and no other): the folders made later too, as they come."""
        with self.music_lock:
            for wd, folder in list(self.music_watched.items()):
                if not any(folder == root or root in folder.parents for root in roots):
                    self.libc.inotify_rm_watch(self.music_inotify, wd)
                    del self.music_watched[wd]
        for root in roots:
            self.watch_music_tree(root)

    def watch_music_tree(self, top: Path) -> None:
        for folder, _dirs, _files in os.walk(top):
            with self.music_lock:
                wd = self.libc.inotify_add_watch(self.music_inotify, os.fsencode(folder), MUSIC_EVENTS)
                if wd >= 0:  # The same folder again (renamed): the same watch, under its new name
                    self.music_watched[wd] = Path(folder)

    def follow_music(self) -> None:
        def read():
            while True:
                select.select([self.music_inotify], [], [])
                data, offset = os.read(self.music_inotify, 65536), 0
                while offset + _INOTIFY_EVENT.size <= len(data):
                    wd, mask, _cookie, length = _INOTIFY_EVENT.unpack_from(data, offset)
                    offset += _INOTIFY_EVENT.size
                    name = os.fsdecode(data[offset:offset + length].rstrip(b"\0"))
                    offset += length
                    with self.music_lock:
                        folder = self.music_watched.get(wd)
                        if mask & IN_IGNORED:  # Its folder deleted (or no longer watched)
                            self.music_watched.pop(wd, None)
                            continue
                    if folder is not None and mask & IN_ISDIR and mask & (IN_CREATE | IN_MOVED_TO):
                        self.watch_music_tree(folder / name)
                    # A file being written (Proton Drive's .proton-drive-tmp-*) is not there yet
                    if mask & IN_Q_OVERFLOW or not name.startswith((".", "~")):
                        self.music_arrived()
        threading.Thread(target=read, daemon=True).start()


def scan_music(api: "Api") -> None:
    """Have Jellyfin scan its music libraries for files added, moved or deleted (as its own
    Scan Library of one library does): queued, it adds what is new, which posts ItemAdded."""
    for folder in api.get("/Library/VirtualFolders"):
        if folder.get("CollectionType") == "music":
            log.info("Scanning the library %s for its new files", folder["Name"])
            api.post(f"/Items/{folder['ItemId']}/Refresh", {}, recursive="true", metadataRefreshMode="Default",
                     imageRefreshMode="Default", replaceAllMetadata="false", replaceAllImages="false")


def music_folders(done: "Pass | None") -> list[Path]:
    try:
        return done.music_roots() if done is not None else []
    except OSError:
        return []


def watched_folders(done: "Pass | None") -> list[Path]:
    """The folders whose changes wake the mirror: its own (state arriving through Proton
    Drive), the art folders of the items waiting for theirs, Jellyfin's settings files and
    each library's (its options.xml)."""
    mirror = mirror_dir()
    folders = [mirror, CONFIG_DIR, DATA_DIR / "root/default"]
    try:
        folders += [p for p in (DATA_DIR / "root/default").iterdir() if p.is_dir()]
    except OSError:
        pass
    if done is not None:
        folders += [done.art_dir(done.known["items"].get(jid, "")) for jid in done.known.get("waiting", {})
                    if done.known["items"].get(jid)]
    return folders


def run() -> None:
    watch = Watch()
    watch.serve_webhook()
    watch.follow_journal()
    watch.follow_files()
    watch.follow_music()
    reasons = ["start"]
    while True:
        log.debug("Pass for %s", ", ".join(reasons[:5]))
        if reasons == ["music"]:
            try:
                scan_music(Api(api_key()))
            except Exception:
                log.exception("Music scan failed")
            reasons = watch.wait()
            continue
        done = None
        try:
            done = one_pass()
        except Exception:
            log.exception("Pass failed")
        watch.note_own([mirror_dir() / "state.json"])
        watch.watch_files(watched_folders(done))
        if done is not None:  # Jellyfin up: its music libraries' folders
            watch.watch_music(music_folders(done))
        reasons = ["more"] if done is not None and done.more else watch.wait()


def init() -> None:
    path = mirror_dir() / "state.json"
    if path.exists():
        print(f"{path} already exists")
        return
    write_json(path, empty_state())
    print(f"Created {path}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    commands = {"prepare": prepare, "run": run, "once": one_pass, "init": init}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(f"Usage: {Path(sys.argv[0]).name} {'|'.join(commands)}")
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()

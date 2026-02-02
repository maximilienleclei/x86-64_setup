"""SteamGridDB art fetching functionality."""

import hashlib
import logging

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QPixmap

from .launcher_config import get_covers_dir, get_icons_dir, get_logos_dir

log = logging.getLogger("launcher.cover_art_fetcher")


class SingleArtFetcher(QThread):
    """Fetches art for a single game from SteamGridDB."""

    hero_ready = pyqtSignal(int, object)  # game_id, QPixmap
    icon_ready = pyqtSignal(int, object)  # game_id, QPixmap
    logo_ready = pyqtSignal(int, object)  # game_id, QPixmap

    def __init__(self, game, api_key: str, fetch_hero: bool, fetch_icon: bool, fetch_logo: bool = False, parent=None):
        super().__init__(parent)
        self.game = game
        self.api_key = api_key
        self.fetch_hero = fetch_hero
        self.fetch_icon = fetch_icon
        self.fetch_logo = fetch_logo

    def run(self):
        import requests

        if not self.api_key:
            return

        headers = {"Authorization": f"Bearer {self.api_key}"}
        hash_name = hashlib.md5(self.game.normalized_title.encode()).hexdigest()

        try:
            # Search for game
            search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{self.game.title}"
            response = requests.get(search_url, headers=headers, timeout=10)

            if response.status_code != 200:
                return

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return

            sgdb_game_id = data["data"][0]["id"]

            # Fetch hero
            if self.fetch_hero:
                hero_path = get_covers_dir() / f"{hash_name}.jpg"
                if not hero_path.exists():
                    hero_url = self._fetch_art_url(sgdb_game_id, "heroes", headers, requests)
                    if hero_url:
                        resp = requests.get(hero_url, timeout=15)
                        if resp.status_code == 200:
                            hero_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.hero_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched hero for '{self.game.title}'")

            # Fetch icon
            if self.fetch_icon:
                icon_path = get_icons_dir() / f"{hash_name}.png"
                if not icon_path.exists():
                    icon_url = self._fetch_art_url(sgdb_game_id, "icons", headers, requests)
                    if icon_url:
                        resp = requests.get(icon_url, timeout=15)
                        if resp.status_code == 200:
                            icon_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.icon_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched icon for '{self.game.title}'")

            # Fetch logo
            if self.fetch_logo:
                logo_path = get_logos_dir() / f"{hash_name}.png"
                if not logo_path.exists():
                    logo_url = self._fetch_art_url(sgdb_game_id, "logos", headers, requests)
                    if logo_url:
                        resp = requests.get(logo_url, timeout=15)
                        if resp.status_code == 200:
                            logo_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.logo_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched logo for '{self.game.title}'")

        except Exception as e:
            log.debug(f"SingleArtFetcher: error for '{self.game.title}': {e}")

    def _fetch_art_url(self, sgdb_game_id: int, art_type: str, headers: dict, requests) -> str | None:
        try:
            url = f"https://www.steamgriddb.com/api/v2/{art_type}/game/{sgdb_game_id}"
            params = {"types": "static"}
            response = requests.get(url, headers=headers, params=params, timeout=10)

            if response.status_code != 200:
                return None

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return None

            return data["data"][0]["url"]
        except Exception:
            return None


class ArtSyncThread(QThread):
    """Background thread to sync all missing art for all games."""

    progress = pyqtSignal(int, int, str)  # current, total, game_title
    finished_sync = pyqtSignal(int, int, int)  # heroes_downloaded, icons_downloaded, logos_downloaded

    def __init__(self, games: list, api_key: str, parent=None):
        super().__init__(parent)
        self.games = games
        self.api_key = api_key
        self._stop_requested = False

    def request_stop(self):
        self._stop_requested = True

    def run(self):
        import requests
        import time

        if not self.api_key:
            log.warning("ArtSyncThread: No API key configured, skipping sync")
            return

        headers = {"Authorization": f"Bearer {self.api_key}"}
        heroes_downloaded = 0
        icons_downloaded = 0
        logos_downloaded = 0

        # Find games missing art
        games_to_sync = []
        for game in self.games:
            hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
            hero_path = get_covers_dir() / f"{hash_name}.jpg"
            icon_path = get_icons_dir() / f"{hash_name}.png"
            logo_path = get_logos_dir() / f"{hash_name}.png"

            missing_hero = not hero_path.exists()
            missing_icon = not icon_path.exists()
            missing_logo = not logo_path.exists()

            if missing_hero or missing_icon or missing_logo:
                games_to_sync.append((game, hash_name, missing_hero, missing_icon, missing_logo))

        total = len(games_to_sync)
        if total == 0:
            log.info("ArtSyncThread: All art is already downloaded")
            self.finished_sync.emit(0, 0, 0)
            return

        log.info(f"ArtSyncThread: Starting sync for {total} games with missing art")

        for i, (game, hash_name, missing_hero, missing_icon, missing_logo) in enumerate(games_to_sync):
            if self._stop_requested:
                log.info("ArtSyncThread: Stop requested, aborting sync")
                break

            self.progress.emit(i + 1, total, game.title)

            try:
                # Search for game on SteamGridDB
                search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{game.title}"
                response = requests.get(search_url, headers=headers, timeout=10)

                if response.status_code != 200:
                    continue

                data = response.json()
                if not data.get("success") or not data.get("data"):
                    continue

                sgdb_game_id = data["data"][0]["id"]

                # Fetch missing hero
                if missing_hero:
                    hero_path = get_covers_dir() / f"{hash_name}.jpg"
                    hero_url = self._fetch_art_url(sgdb_game_id, "heroes", headers, requests)
                    if hero_url:
                        resp = requests.get(hero_url, timeout=15)
                        if resp.status_code == 200:
                            hero_path.write_bytes(resp.content)
                            heroes_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded hero for '{game.title}'")

                # Fetch missing icon
                if missing_icon:
                    icon_path = get_icons_dir() / f"{hash_name}.png"
                    icon_url = self._fetch_art_url(sgdb_game_id, "icons", headers, requests)
                    if icon_url:
                        resp = requests.get(icon_url, timeout=15)
                        if resp.status_code == 200:
                            icon_path.write_bytes(resp.content)
                            icons_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded icon for '{game.title}'")

                # Fetch missing logo
                if missing_logo:
                    logo_path = get_logos_dir() / f"{hash_name}.png"
                    logo_url = self._fetch_art_url(sgdb_game_id, "logos", headers, requests)
                    if logo_url:
                        resp = requests.get(logo_url, timeout=15)
                        if resp.status_code == 200:
                            logo_path.write_bytes(resp.content)
                            logos_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded logo for '{game.title}'")

                # Small delay to be nice to the API
                time.sleep(0.1)

            except Exception as e:
                log.debug(f"ArtSyncThread: error for '{game.title}': {e}")
                continue

        log.info(f"ArtSyncThread: Sync complete - heroes: {heroes_downloaded}, icons: {icons_downloaded}, logos: {logos_downloaded}")
        self.finished_sync.emit(heroes_downloaded, icons_downloaded, logos_downloaded)

    def _fetch_art_url(self, sgdb_game_id: int, art_type: str, headers: dict, requests) -> str | None:
        try:
            url = f"https://www.steamgriddb.com/api/v2/{art_type}/game/{sgdb_game_id}"
            params = {"types": "static"}
            response = requests.get(url, headers=headers, params=params, timeout=10)

            if response.status_code != 200:
                return None

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return None

            return data["data"][0]["url"]
        except Exception:
            return None

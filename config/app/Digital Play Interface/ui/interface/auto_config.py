"""Launch configs made on Play, without Setup: a Windows game without a usable
config gets one as Steam starts it (play/steam_launch.py), else from its guessed exe (play.config.guessed_config); a
Steam game's config is corrected to how Steam starts it; in a
background thread (it looks at the game's folders, on drives that may be asleep)."""

import logging
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import pyqtSignal

from library.registry import Game
from play.config import (LaunchConfig, config_to_play, game_folder_of, get_config, guessed_config, is_usable,
                         proton_choice)
from play import launchers, proton, rewired, steam_id, steam_launch, upscalers
from play.exe_guess import load_index
from play.online import plays_online, through_steam

from .background import BackgroundWorker

log = logging.getLogger("ui.interface.auto_config")


class AutoConfigJob(BackgroundWorker):
    """done(game, config, made, steam): its usable config, its exe in the copy
    to play (made False), a new one
    from the guessed exe (made True: not saved yet), or None if there's none; steam:
    the game plays online through the Steam client (play/online.py through_steam())."""

    done = pyqtSignal(object, object, bool, bool)

    def __init__(self, game: Game, folders: list[str]):
        super().__init__()
        self._game = game
        self._folders = folders

    def run(self):
        game = self._game
        for folder in self._folders:  # Every player, not 4, in a Rewired game (before its command is made)
            try:
                rewired.prepare(folder)
            except Exception:  # (Never leave Play waiting on it)
                log.exception(f"Rewired's settings of '{game.name}' unchecked")
        launcher = launchers.of(game.source)
        if launcher:  # Its publisher's launcher's app, whatever was set up before
            self.done.emit(game, launchers.config(launcher), True, False)
            return
        saved = config_to_play(get_config(game.normalized_title), self._folders)
        config = saved
        app_id = self._steam_id()
        try:
            if config is not None and app_id and not config.steam_app_id:  # A Steam game not bought there
                config = replace(config, steam_app_id=app_id)
            config = steam_launch.apply(config, self._folders)  # As Steam starts it, if Steam says how
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"Starting '{game.name}' as Steam would failed")
        if is_usable(config):
            if config != saved:
                log.info(f"'{game.name}' started as Steam starts it: {config.executable_path} {config.arguments or ''}")
            # (Changed: saved as a new one would be)
            self.done.emit(game, self._with_choice(config), config != saved, self._through_steam(config))
            return
        made: LaunchConfig | None = None
        try:
            made = guessed_config(game.title, [game.name, game.title], app_id, self._folders)
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"Guessing how to start '{game.name}' failed")
        log.info(f"Guessed launch config for '{game.name}': {made}")
        made = made and self._with_choice(made)
        self.done.emit(game, made, made is not None, self._through_steam(made))

    def _steam_id(self) -> int | None:
        """The game's Steam app ID: the library's, else its copy's or Ludusavi's (play/steam_id.py); one whose
        launch entries aren't kept yet asked of Steam meanwhile, for its next start (play/steam_launch.py)."""
        game = self._game
        app_id, unconfirmed = game.steam_app_id, None
        if not app_id:
            try:
                app_id, unconfirmed = steam_id.of([game.name, game.title], self._folders)
            except Exception:  # (Never leave Play waiting on it)
                log.exception(f"Finding '{game.name}''s Steam app ID failed")
            if app_id:
                log.info(f"'{game.name}' is Steam's app {app_id}")
        ask = app_id if app_id and steam_launch.known(app_id) is None else unconfirmed
        if ask:
            import threading
            threading.Thread(target=steam_launch.fetch_all, args=([ask],), daemon=True).start()
        return app_id

    def _with_choice(self, config: LaunchConfig) -> LaunchConfig:
        """With the game's Proton build here: the newest, or the one chosen for it (launch.json's: any machine's, long
        ago), its launch options (the Proton button, play/proton.py) and the newer upscaler it gets (play/upscalers.py)."""
        choice = proton_choice(self._game) if config.proton_version else None
        if choice is None or choice.used is None:
            return config
        return replace(config, proton_version=choice.used, options=choice.options,
                       logged=not choice.proven, upscaler=self._upscaler(config))

    def _upscaler(self, config: LaunchConfig) -> str | None:
        if not config.executable_path:
            return None
        try:
            folder = game_folder_of(Path(config.executable_path), self._folders)
            chosen = upscalers.choose(folder, plays_online(self._game),
                                      optiscaler=not proton.refused_optiscaler(self._game.normalized_title))
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"The upscalers of '{self._game.name}' unchecked")
            return None
        if chosen:
            log.info(f"'{self._game.name}' starts with {chosen}")
        return chosen

    def _through_steam(self, config: LaunchConfig | None) -> bool:
        if config is None or not plays_online(self._game):
            return False
        try:
            steam = through_steam(config.steam_app_id, self._folders)
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"Deciding whether '{self._game.name}' needs Steam failed")
            return False
        log.info(f"'{self._game.name}' plays online {'through Steam' if steam else 'without Steam'}")
        return steam


class IndexWarmup(BackgroundWorker):
    """At startup: index Ludusavi's manifest (~10 s the first time, and when it
    changed), so the first Play of a game without a config doesn't wait for it."""

    def run(self):
        try:
            load_index()
        except Exception:
            log.exception("Indexing Ludusavi's manifest failed")

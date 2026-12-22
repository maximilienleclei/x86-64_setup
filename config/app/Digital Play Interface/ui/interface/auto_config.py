"""Launch configs made on Play, without Setup: a Windows game without a usable
config gets one from its guessed exe (play.config.guessed_config), in a
background thread (it looks at the game's folders, on drives that may be asleep)."""

import logging
from dataclasses import replace

from PyQt6.QtCore import pyqtSignal

from library.registry import Game
from play.config import LaunchConfig, config_to_play, get_config, guessed_config, is_usable, proton_choice
from play import launchers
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
        launcher = launchers.of(game.source)
        if launcher:  # Its publisher's launcher's app, whatever was set up before
            self.done.emit(game, launchers.config(launcher), True, False)
            return
        config = config_to_play(get_config(game.normalized_title), self._folders)
        if is_usable(config):
            self.done.emit(game, self._with_choice(config), False, self._through_steam(config))
            return
        made: LaunchConfig | None = None
        try:
            made = guessed_config(game.title, [game.name, game.title], game.steam_app_id, self._folders)
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"Guessing how to start '{game.name}' failed")
        log.info(f"Guessed launch config for '{game.name}': {made}")
        made = made and self._with_choice(made)
        self.done.emit(game, made, made is not None, self._through_steam(made))

    def _with_choice(self, config: LaunchConfig) -> LaunchConfig:
        """With the game's Proton build here: the newest, or the one chosen for it (launch.json's: any machine's, long
        ago), and its launch options (the Proton button, play/proton.py)."""
        choice = proton_choice(self._game) if config.proton_version else None
        if choice is None or choice.used is None:
            return config
        return replace(config, proton_version=choice.used, options=choice.options,
                       logged=not choice.proven)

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

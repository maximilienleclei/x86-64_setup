"""Launch configs made on Play, without Setup: a Windows game without a usable
config gets one from its guessed exe (play.config.guessed_config), in a
background thread (it looks at the game's folders, on drives that may be asleep)."""

import logging

from PyQt6.QtCore import pyqtSignal

from library.registry import Game
from play.config import LaunchConfig, get_config, guessed_config, is_usable
from play.exe_guess import load_index

from .background import BackgroundWorker

log = logging.getLogger("ui.interface.auto_config")


class AutoConfigJob(BackgroundWorker):
    """done(game, config, made): its usable config (made False), a new one from
    the guessed exe (made True: not saved yet), or None if there's none."""

    done = pyqtSignal(object, object, bool)

    def __init__(self, game: Game, folders: list[str]):
        super().__init__()
        self._game = game
        self._folders = folders

    def run(self):
        game = self._game
        config = get_config(game.normalized_title)
        if is_usable(config):
            self.done.emit(game, config, False)
            return
        made: LaunchConfig | None = None
        try:
            made = guessed_config(game.title, [game.name, game.title], game.steam_app_id, self._folders)
        except Exception:  # (Never leave Play waiting on it)
            log.exception(f"Guessing how to start '{game.name}' failed")
        log.info(f"Guessed launch config for '{game.name}': {made}")
        self.done.emit(game, made, made is not None)


class IndexWarmup(BackgroundWorker):
    """At startup: index Ludusavi's manifest (~10 s the first time, and when it
    changed), so the first Play of a game without a config doesn't wait for it."""

    def run(self):
        try:
            load_index()
        except Exception:
            log.exception("Indexing Ludusavi's manifest failed")

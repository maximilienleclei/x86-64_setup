"""Game process management."""

import os
import signal
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable


@dataclass
class ProcessConfig:
    command: str
    working_dir: str | None = None
    env: dict[str, str] | None = None
    use_gamescope: bool = False
    gamescope_args: list[str] | None = None


class ProcessManager:
    def __init__(
        self,
        on_started: Callable[[str], None] | None = None,
        on_stopped: Callable[[str, int], None] | None = None,
        on_error: Callable[[str, str], None] | None = None,
    ):
        self._on_started = on_started
        self._on_stopped = on_stopped
        self._on_error = on_error
        self._process: subprocess.Popen | None = None
        self._game_title: str = ""
        self._monitor_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def current_game(self) -> str:
        return self._game_title if self.is_running else ""

    def launch(self, title: str, config: ProcessConfig) -> bool:
        if self.is_running:
            return False

        self._game_title = title
        command = config.command

        if config.use_gamescope:
            args = config.gamescope_args or ["-f"]
            command = "gamescope " + " ".join(args) + " -- " + command

        env = os.environ.copy()
        if config.env:
            env.update(config.env)

        try:
            self._process = subprocess.Popen(
                ["/bin/sh", "-c", command],
                cwd=config.working_dir,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            if self._on_started:
                self._on_started(title)

            self._monitor_thread = threading.Thread(target=self._monitor, daemon=True)
            self._monitor_thread.start()
            return True

        except Exception as e:
            if self._on_error:
                self._on_error(title, str(e))
            return False

    def _monitor(self):
        if self._process is None:
            return
        exit_code = self._process.wait()
        title = self._game_title
        self._game_title = ""
        self._process = None
        if self._on_stopped:
            self._on_stopped(title, exit_code)

    def kill(self):
        if not self.is_running or self._process is None:
            return
        try:
            os.killpg(os.getpgid(self._process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self._process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(self._process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def launch_steam(self, title: str, app_id: int, use_gamescope: bool = False) -> bool:
        config = ProcessConfig(command=f"steam steam://rungameid/{app_id}", use_gamescope=use_gamescope)
        return self.launch(title, config)

    def launch_flatpak(self, title: str, app_id: str, use_gamescope: bool = False) -> bool:
        config = ProcessConfig(command=f"flatpak run {app_id}", use_gamescope=use_gamescope)
        return self.launch(title, config)

    def cleanup(self):
        """Clean up resources on shutdown."""
        self.kill()

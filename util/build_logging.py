"""Automatic journald and persisted transcript support for build.py."""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path


JOURNAL_SOCKET = "/run/systemd/journal/socket"
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_QUOTED_PASSWORD = re.compile(r"(-p\s+)(['\"])([^'\"]*)\2")
_UNQUOTED_PASSWORD = re.compile(r"(-p\s+)(\S+)")
_manager: "BuildLogManager | None" = None


def redact_command(command: str) -> str:
    """Redact password values from commands before they enter a log."""
    redacted = _QUOTED_PASSWORD.sub(r"\1\2<redacted>\2", command)
    return _UNQUOTED_PASSWORD.sub(r"\1<redacted>", redacted)


class _JournalClient:
    """Small stdlib-only client for the local systemd journal socket."""

    def __init__(self, mode: str) -> None:
        self.mode = mode

    def send(self, message: str, priority: int = 6, kind: str = "python") -> None:
        if not os.path.exists(JOURNAL_SOCKET):
            return

        clean_message = _ANSI_ESCAPE.sub("", message).replace("\x00", "")
        for line in clean_message.splitlines() or [clean_message]:
            if not line:
                continue
            fields = (
                f"MESSAGE={line}",
                f"PRIORITY={priority}",
                "SYSLOG_IDENTIFIER=x86-64-setup",
                f"X86_64_SETUP_MODE={self.mode}",
                f"X86_64_SETUP_KIND={kind}",
            )
            payload = ("\n".join(fields) + "\n").encode("utf-8", errors="replace")
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as journal:
                    journal.sendto(payload, JOURNAL_SOCKET)
            except OSError:
                # The live environment may not be running journald. Logging must
                # never make an otherwise valid build fail.
                return


class _JournalHandler(logging.Handler):
    def __init__(self, journal: _JournalClient) -> None:
        super().__init__()
        self.journal = journal

    def emit(self, record: logging.LogRecord) -> None:
        try:
            priority = _journal_priority(record.levelno)
            message = self.format(record)
            if record.exc_info:
                message = f"{message}\n{self.formatException(record.exc_info)}"
            self.journal.send(message, priority=priority)
        except Exception:
            # Journald is best-effort and must not interfere with the build.
            self.handleError(record)


def _journal_priority(level: int) -> int:
    if level >= logging.CRITICAL:
        return 2
    if level >= logging.ERROR:
        return 3
    if level >= logging.WARNING:
        return 4
    if level >= logging.INFO:
        return 6
    return 7


class BuildLogManager:
    """Route build logs to journald, USB storage, and the target system."""

    def __init__(self, mode: str) -> None:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.mode = mode
        self.journal = _JournalClient(mode)
        self.temp_path = (
            Path(tempfile.gettempdir())
            / f"x86-64-setup-{mode}-{timestamp}-{os.getpid()}.log"
        )
        self.transcript_path = self.temp_path
        self._formatter = logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        )
        self._file_handlers: list[logging.FileHandler] = []
        self._journal_handler = _JournalHandler(self.journal)
        self._journal_handler.setFormatter(self._formatter)
        usb_log_dir = os.environ.get("X86_64_SETUP_LOG_DIR")
        if usb_log_dir:
            usb_path = Path(usb_log_dir) / self.temp_path.name
            try:
                usb_path.parent.mkdir(parents=True, exist_ok=True)
                self._add_file_handler(usb_path)
                self.transcript_path = usb_path
            except OSError:
                self._add_file_handler(self.temp_path)
        else:
            self._add_file_handler(self.temp_path)

        root_logger = logging.getLogger()
        root_logger.addHandler(self._journal_handler)
        self.journal.send(
            f"Started automatic {mode} build logging; transcript: {self.transcript_path}",
            kind="lifecycle",
        )

    def _add_file_handler(self, path: Path) -> None:
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(self._formatter)
        logging.getLogger().addHandler(file_handler)
        self._file_handlers.append(file_handler)

    def _flush_file_handlers(self) -> None:
        for file_handler in self._file_handlers:
            file_handler.flush()

    def _remove_file_handlers(self) -> None:
        for file_handler in self._file_handlers:
            file_handler.flush()
            file_handler.close()
            logging.getLogger().removeHandler(file_handler)
        self._file_handlers.clear()

    def promote_to_persisted(self, log_dir: Path) -> Path | None:
        """Move the transcript onto the persisted target filesystem."""
        target_path = log_dir / self.transcript_path.name

        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            self._flush_file_handlers()
            shutil.copyfile(self.transcript_path, target_path)
            self._add_file_handler(target_path)
            self.journal.send(
                f"Persisted build transcript at {target_path}",
                kind="lifecycle",
            )
        except OSError as error:
            # A logging destination must never turn into a build failure. Keep
            # the temporary transcript active if the target path is unavailable.
            if not self._file_handlers:
                self._add_file_handler(self.transcript_path)
            self.journal.send(
                f"Could not persist build transcript at {target_path}: {error}",
                priority=4,
                kind="lifecycle",
            )
            return None
        return target_path

    def command_output(self, output: str) -> None:
        """Mirror child-process output to the terminal, journal, and transcript."""
        sys.stdout.write(output)
        sys.stdout.flush()

        clean_output = _ANSI_ESCAPE.sub("", output).replace("\x00", "")
        for line in clean_output.splitlines() or [clean_output]:
            if not line:
                continue
            self.journal.send(line, kind="command")
            record = logging.LogRecord(
                name="command",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg="%s",
                args=(line,),
                exc_info=None,
            )
            for file_handler in self._file_handlers:
                file_handler.handle(record)

    def prepare_for_cleanup(self) -> None:
        """Close target-mounted files before cleanup unmounts /mnt/build."""
        self._remove_file_handlers()

    def close(self) -> None:
        self.prepare_for_cleanup()
        logging.getLogger().removeHandler(self._journal_handler)
        self._journal_handler.close()


def initialize_build_logging(mode: str) -> None:
    """Enable automatic logging for one build (install or update) invocation."""
    global _manager
    if _manager is not None:
        _manager.close()
    _manager = BuildLogManager(mode)


def promote_build_log(log_dir: Path) -> Path | None:
    if _manager is None:
        return None
    return _manager.promote_to_persisted(log_dir)


def log_command_output(output: str) -> None:
    if _manager is None:
        sys.stdout.write(output)
        sys.stdout.flush()
        return
    _manager.command_output(output)


def run_logged_command(command: str) -> subprocess.CompletedProcess[str]:
    """Run a command while mirroring its combined output to all log sinks."""
    if _manager is None:
        return subprocess.run(command, shell=True, stdout=None, stderr=None)

    process = subprocess.Popen(
        command,
        shell=True,
        stdin=None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    assert process.stdout is not None
    captured_output: list[str] = []
    for output in process.stdout:
        captured_output.append(output)
        log_command_output(output)
    process.stdout.close()
    returncode = process.wait()
    return subprocess.CompletedProcess(
        command,
        returncode,
        stdout="".join(captured_output),
    )


def prepare_build_log_for_cleanup() -> None:
    if _manager is not None:
        _manager.prepare_for_cleanup()


def finish_build_logging() -> None:
    global _manager
    if _manager is not None:
        _manager.close()
        _manager = None

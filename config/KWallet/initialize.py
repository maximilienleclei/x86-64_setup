#!/usr/bin/python
"""Create and unlock the managed passwordless KWallet, if necessary.

KWallet does not expose a public non-interactive "create wallet" command.  It
does, however, have the same pre-hashed-password hand-off used by
kwallet-pam.  Supplying the PBKDF2 hash for an empty password lets the daemon
create the normal ``kdewallet`` file without opening a password dialog.

This is intentionally an installer helper, not a wallet-format generator. It
lets the installed KWallet version create and validate its own files.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time


WALLET_NAME = "kdewallet"
SALT_SIZE = 56
KEY_SIZE = 56
PBKDF2_ITERATIONS = 50_000
KSECRETD = "/usr/bin/ksecretd"


def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def _wallet_dir() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME")
    if data_home:
        return Path(data_home) / "kwalletd"
    return _home() / ".local/share/kwalletd"


def _wallet_path() -> Path:
    return _wallet_dir() / f"{WALLET_NAME}.kwl"


def _salt_path() -> Path:
    return _wallet_dir() / f"{WALLET_NAME}.salt"


def _valid_wallet(path: Path) -> bool:
    """Match KWallet's own minimum-size check for a wallet file."""
    try:
        return path.is_file() and path.stat().st_size >= 60
    except OSError:
        return False


def _read_valid_salt(path: Path) -> bytes | None:
    try:
        salt = path.read_bytes()
    except OSError:
        return None
    return salt if len(salt) == SALT_SIZE else None


def _write_atomically(path: Path, contents: bytes) -> None:
    """Write a private file without exposing a partially-written salt."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            view = memoryview(contents)
            while view:
                written = os.write(fd, view)
                view = view[written:]
        finally:
            os.close(fd)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _ensure_salt() -> bytes:
    salt_path = _salt_path()
    salt = _read_valid_salt(salt_path)
    if salt is not None:
        return salt

    salt = secrets.token_bytes(SALT_SIZE)
    _write_atomically(salt_path, salt)
    return salt


def _environment_for_daemon(socket_path: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment["PAM_KWALLET5_LOGIN"] = str(socket_path)
    # The build runs without a display.  ksecretd is a headless daemon, and
    # the offscreen platform prevents Qt from trying to open one there.
    environment["QT_QPA_PLATFORM"] = "offscreen"
    return environment


def _write_all(fd: int, contents: bytes) -> None:
    view = memoryview(contents)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _send_session_environment(
    client: socket.socket, environment: dict[str, str]
) -> None:
    # This mirrors pam_kwallet_init's hand-off.  Values containing newlines
    # cannot be represented by that protocol and are not useful to ksecretd.
    for name, value in environment.items():
        if "\n" in name or "\n" in value:
            continue
        client.sendall(f"{name}={value}\n".encode())


def _start_pam_mode(key: bytes) -> subprocess.Popen[str]:
    """Start ksecretd using the same startup protocol as kwallet-pam."""
    with tempfile.TemporaryDirectory(prefix="x86-64-setup-kwallet-") as temporary:
        socket_path = Path(temporary) / "pam.socket"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(socket_path))
        server.listen(1)
        read_fd, write_fd = os.pipe()
        environment = _environment_for_daemon(socket_path)
        process: subprocess.Popen[str] | None = None
        try:
            process = subprocess.Popen(
                [KSECRETD, "--pam-login", str(read_fd), str(server.fileno())],
                env=environment,
                pass_fds=(read_fd, server.fileno()),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            os.close(read_fd)
            read_fd = -1
            _write_all(write_fd, key)
            os.close(write_fd)
            write_fd = -1

            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            deadline = time.monotonic() + 10
            try:
                while True:
                    try:
                        client.connect(str(socket_path))
                        break
                    except (ConnectionRefusedError, FileNotFoundError):
                        if process.poll() is not None:
                            stdout, stderr = process.communicate()
                            detail = (
                                stderr.strip()
                                or stdout.strip()
                                or "no daemon output"
                            )
                            raise RuntimeError(
                                "ksecretd exited before accepting its PAM socket: "
                                f"{detail}"
                            )
                        if time.monotonic() >= deadline:
                            raise RuntimeError(
                                "ksecretd did not accept its PAM socket"
                            )
                        time.sleep(0.05)
                _send_session_environment(client, environment)
            finally:
                client.close()

            # The environment socket has completed its one-time hand-off.  The
            # daemon no longer needs the temporary directory or socket path.
            return process
        except Exception:
            if process is not None and process.poll() is None:
                process.kill()
            if process is not None:
                process.communicate()
            raise
        finally:
            if read_fd >= 0:
                os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)
            server.close()


def _stop_daemon(process: subprocess.Popen[str]) -> tuple[str, str]:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    try:
        stdout, stderr = process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
    return stdout, stderr


def initialize_wallet() -> bool:
    wallet_dir = _wallet_dir()
    wallet_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(wallet_dir, 0o700)

    wallet_path = _wallet_path()
    if wallet_path.exists():
        if not _valid_wallet(wallet_path):
            raise RuntimeError(
                f"Existing {WALLET_NAME} file is invalid; refusing to replace it"
            )
        # The installer must never guess an existing wallet password or
        # rewrite existing credentials.  New builds use the canonical name;
        # existing data remains available for normal KWallet/PAM handling.
        print(f"Preserving existing {WALLET_NAME}")
        return True

    salt = _ensure_salt()
    key = hashlib.pbkdf2_hmac(
        "sha512",
        b"",
        salt,
        PBKDF2_ITERATIONS,
        KEY_SIZE,
    )
    process = _start_pam_mode(key)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if _valid_wallet(wallet_path):
                # pamOpen creates the file before returning the handle.  The
                # process is then stopped so image assembly does not leave a
                # daemon attached to its temporary D-Bus session.
                print(f"Initialized passwordless {WALLET_NAME}")
                _stop_daemon(process)
                return True
            if process.poll() is not None:
                break
            time.sleep(0.1)
        stdout, stderr = _stop_daemon(process)
    except Exception:
        _stop_daemon(process)
        raise

    detail = stderr.strip() or stdout.strip() or "no daemon output"
    raise RuntimeError(f"Could not initialize {WALLET_NAME}: {detail}")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] != "--initialize":
        print(f"usage: {sys.argv[0]} --initialize", file=sys.stderr)
        return 2
    try:
        return 0 if initialize_wallet() else 1
    except (OSError, RuntimeError) as error:
        print(f"KWallet initialization failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

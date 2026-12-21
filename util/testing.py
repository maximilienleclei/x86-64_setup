"""Shared test helper: run build steps against a throwaway build root.

Usage::

    from util.testing import fake_build

    with fake_build() as build:
        some_step._setup_something("max")

        text = build.read("/etc/some.conf")           # file the step wrote
        self.assertTrue(build.path("/usr/local/bin/x").exists())
        self.assertIn("systemctl enable x", build.chroot_commands)

Inside the ``with`` block:

* ``build_path()``, ``user_home()`` and ``write_file()`` operate below a
  temporary directory instead of ``/mnt/build``;
* ``run_cmd()``, ``chroot()`` and ``chroot_user()`` run nothing. Every command
  is recorded and reported as successful.

This works for every step module no matter how it imported the helpers, so
test do not need to patch ``build_path``/``chroot`` module by module.
"""

import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator
from unittest.mock import patch
from urllib.error import URLError

import util.shell


@dataclass
class FakeBuild:
    root: Path
    #: Every shell command, exactly as it would have been executed.
    commands: list[str] = field(default_factory=list)

    def path(self, absolute_path: str) -> Path:
        """Return where ``absolute_path`` of the target system lives on disk."""
        return self.root / absolute_path.lstrip("/")

    def home(self, username: str = "max") -> Path:
        return self.root / "home" / username

    def read(self, absolute_path: str) -> str:
        return self.path(absolute_path).read_text()

    @property
    def chroot_commands(self) -> list[str]:
        """Commands passed to ``chroot()``, without the arch-chroot prefix.

        ``chroot_user()`` commands appear as ``su - <user> -c '<command>'``.
        """
        prefix = f"arch-chroot {self.root} "
        return [
            command.removeprefix(prefix)
            for command in self.commands
            if command.startswith(prefix)
        ]


def no_network() -> None:
    """Steps that ask a project for its newest release find it out of reach, at once: asked for real, a few test
    runs use up GitHub's requests of the hour, then each one waits for its retries."""
    from build import he_upstream_packages

    def unreachable(url: str, method: str = "GET"):
        raise URLError(f"a test never uses the network ({url})")

    he_upstream_packages._open = unreachable


@contextmanager
def fake_build() -> Iterator[FakeBuild]:
    with TemporaryDirectory() as temporary:
        build = FakeBuild(Path(temporary))

        def record(command: str) -> subprocess.CompletedProcess[str]:
            build.commands.append(command)
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(util.shell, "BUILD_ROOT", build.root), patch.object(
            util.shell, "run_logged_command", record
        ):
            # A few early steps keep their own ``BUILD_ROOT`` name. Point any
            # already-imported copy at the temporary root as well.
            copies = [
                module
                for name, module in list(sys.modules.items())
                if name.split(".")[0] in {"build", "util"}
                and module is not util.shell
                and hasattr(module, "BUILD_ROOT")
            ]
            patches = [
                patch.object(module, "BUILD_ROOT", build.root) for module in copies
            ]
            for item in patches:
                item.start()
            try:
                yield build
            finally:
                for item in patches:
                    item.stop()

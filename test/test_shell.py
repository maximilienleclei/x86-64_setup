"""util/shell.py: command failures and quoting."""

import shlex
import subprocess
import unittest
from unittest.mock import patch

import util.shell as shell
from util.testing import fake_build


class RunCmdTests(unittest.TestCase):
    def _run(self, returncode: int, **kwargs):
        result = subprocess.CompletedProcess("x", returncode, "", "")
        with patch.object(shell, "run_logged_command", return_value=result):
            return shell.run_cmd("false -p secret", **kwargs)

    def test_failure_raises_command_error_with_redacted_message(self) -> None:
        with self.assertRaises(shell.CommandError) as raised:
            self._run(3)
        self.assertEqual(raised.exception.returncode, 3)
        self.assertEqual(raised.exception.command, "false -p secret")
        self.assertNotIn("secret", str(raised.exception))

    def test_command_error_is_an_ordinary_exception(self) -> None:
        # ``try/finally`` and ``except Exception`` in callers must see it.
        self.assertTrue(issubclass(shell.CommandError, Exception))

    def test_check_false_returns_the_status(self) -> None:
        self.assertEqual(self._run(3, check=False).returncode, 3)


class ChrootUserQuotingTests(unittest.TestCase):
    def _user_command(self, command: str) -> str:
        """Return what the user's shell receives for ``command``."""
        with fake_build() as build:
            shell.chroot_user(command, "max")
            words = shlex.split(build.commands[-1])
        self.assertEqual(words[2:5], ["su", "-", "max"])
        self.assertEqual(words[5], "-c")
        self.assertEqual(len(words), 7)
        return words[6]

    def test_plain_command_keeps_the_documented_form(self) -> None:
        with fake_build() as build:
            shell.chroot_user("mkdir -p /home/max/app", "max")
            self.assertEqual(
                build.chroot_commands, ["su - max -c 'mkdir -p /home/max/app'"]
            )

    def test_quotes_and_shell_syntax_reach_the_user_shell_unchanged(self) -> None:
        for command in (
            "echo 'single quoted'",
            'ssh-keygen -N "" -C "max@desktop"',
            "sh -c 'echo \"$HOME\"' && printf '%s\\n' it's",
            "curl -fsSL https://example.org/install.sh | env HOME=/x bash",
        ):
            with self.subTest(command=command):
                self.assertEqual(self._user_command(command), command)


if __name__ == "__main__":
    unittest.main()

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "build.sh"


@unittest.skipIf(os.geteuid() == 0, "build.sh refuses to run as root")
class BuildScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.checkout, self.bin = root / "a checkout", root / "bin"
        self.checkout.mkdir()
        self.bin.mkdir()
        shutil.copy(SCRIPT, self.checkout)
        # Stands in for sudo: the same command, without becoming root.
        (self.bin / "sudo").write_text('#!/bin/bash\nexec "$@"\n')
        (self.bin / "sudo").chmod(0o755)
        (self.checkout / ".gitignore").write_text("secrets/\nprivate/\n")
        for folder in ("secrets", "private"):
            (self.checkout / folder).mkdir()
            (self.checkout / folder / "file").write_text("old")
        subprocess.run(["git", "init", "-q", self.checkout], check=True)

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", "-C", self.checkout, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgSign=false", *arguments], check=True, capture_output=True,
        )

    def run_script(
        self, *arguments: str, tool: str = "", commit: bool = True, **environment: str
    ) -> subprocess.CompletedProcess:
        for name in ("build.py", "change_password.py"):
            (self.checkout / name).write_text(tool)
        if commit:
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "x")
        return subprocess.run(
            ["bash", self.checkout / "build.sh", *arguments],
            env={**os.environ, **environment, "PATH": f"{self.bin}:{os.environ['PATH']}"},
            capture_output=True, text=True,
        )

    def test_runs_a_private_copy_without_what_git_ignores(self) -> None:
        result = self.run_script("update", tool=(
            "import os, sys\n"
            "print(os.getcwd(), sys.argv[1:], os.path.exists('private'))\n"
            "print(oct(os.stat('..').st_mode & 0o777))\n"
        ))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/var/tmp/x86-64-setup-checkout.", result.stdout)
        self.assertIn("['update'] False", result.stdout)
        self.assertIn("0o700", result.stdout)
        self.assertFalse(Path(result.stdout.split()[0]).exists())

    def test_changed_secrets_come_back_even_after_a_failure(self) -> None:
        result = self.run_script("change-password", tool=(
            "open('secrets/file', 'w').write('new')\nraise SystemExit(3)\n"
        ))
        self.assertEqual(result.returncode, 3)
        self.assertEqual((self.checkout / "secrets/file").read_text(), "new")

    def test_executable_bits_come_from_git(self) -> None:
        (self.checkout / "a tool").write_text("x")
        git = ["git", "-C", self.checkout]
        subprocess.run([*git, "config", "core.fileMode", "false"], check=True)
        subprocess.run([*git, "add", "a tool"], check=True)
        subprocess.run([*git, "update-index", "--chmod=+x", "a tool"], check=True)
        result = self.run_script(
            "update", tool="import os; print(os.access('a tool', os.X_OK), os.access('build.py', os.X_OK))\n"
        )
        self.assertIn("True False", result.stdout, result.stderr)

    def test_a_strict_umask_does_not_reach_the_build(self) -> None:
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        result = self.run_script("update", tool="import os; print(oct(os.umask(0)))\n")
        self.assertIn("0o22", result.stdout, result.stderr)

    def test_builds_only_a_commit(self) -> None:
        result = self.run_script("update", tool="print('RAN')", commit=False)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("RAN", result.stdout)
        self.assertIn("build.py", result.stderr)
        result = self.run_script(
            "update", tool="print('RAN')", commit=False, X86_64_SETUP_UNCOMMITTED="1"
        )
        self.assertIn("RAN", result.stdout, result.stderr)
        # A password change does not build anything.
        result = self.run_script("change-password", tool="print('RAN')", commit=False)
        self.assertIn("RAN", result.stdout, result.stderr)

    def test_never_installs(self) -> None:
        result = self.run_script("install", tool="open('/dev/stdout','w').write('RAN')")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("RAN", result.stdout)


if __name__ == "__main__":
    unittest.main()

import importlib.util
import io
import runpy
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import build as build_steps

# build.py, the entry point: `import build` is the build/ package of steps beside it, so it is loaded by its path
_ENTRY = Path(__file__).resolve().parents[1] / "build.py"
_spec = importlib.util.spec_from_file_location("build_entry", _ENTRY)
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


class InstallConfirmationTests(unittest.TestCase):
    def test_requires_exact_confirmation_and_identifies_disk(self):
        for response in ("", "yes", "y", "erase", "ERASE", "ERASE "):
            with self.subTest(response=response), patch(
                "builtins.input", return_value=response
            ), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(
                    build.confirm_install("/dev/test-disk"), response == "ERASE"
                )
                self.assertIn("/dev/test-disk", output.getvalue())
                self.assertIn("ERASE ALL DATA", output.getvalue())
                self.assertIn("build.py update", output.getvalue())

    def test_cancelled_entrypoint_never_runs_steps_or_cleanup(self):
        for response in ("", "yes", EOFError(), KeyboardInterrupt()):
            with self.subTest(response=response), ExitStack() as stack:
                stack.enter_context(patch("sys.argv", ["build.py", "install"]))
                stack.enter_context(patch("os.geteuid", return_value=0))
                stack.enter_context(patch("config.util.detect_hostname", return_value="test"))
                stack.enter_context(patch(
                    "config.loader.load_config",
                    return_value=SimpleNamespace(main_disk="/dev/test-disk"),
                ))
                stack.enter_context(patch("util.build_logging.initialize_build_logging"))
                finish = stack.enter_context(patch("util.build_logging.finish_build_logging"))
                network = stack.enter_context(patch("util.live_network.connect_live_wifi"))
                shell = stack.enter_context(patch("util.shell.run_cmd"))
                stack.enter_context(patch("util.shell.acquire_build_lock", return_value=object()))
                steps = [
                    stack.enter_context(patch.object(build_steps, name))
                    for name in vars(build_steps)
                    if callable(getattr(build_steps, name)) and not name.startswith("_")
                ]
                stack.enter_context(patch(
                    "builtins.input",
                    **({"side_effect": response} if isinstance(response, BaseException)
                       else {"return_value": response}),
                ))
                stack.enter_context(redirect_stdout(io.StringIO()))
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_path(str(Path(build.__file__)), run_name="__main__")
                self.assertEqual(stopped.exception.code, 1)
                finish.assert_called_once_with()
                for operation in [network, shell, *steps]:
                    operation.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class SecretsTests(unittest.TestCase):
    def test_a_worktree_gets_the_main_checkouts_secrets(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            worktree, main = Path(folder) / "worktree", Path(folder) / "main"
            worktree.mkdir()
            main.mkdir()
            self.assertFalse(build.link_secrets(worktree, main))
            (main / "private/secrets").mkdir(parents=True)
            (main / "private/secrets" / "krdp_password").write_text("x")
            self.assertTrue(build.link_secrets(worktree, main))
            self.assertEqual((worktree / "private/secrets" / "krdp_password").read_text(), "x")
            self.assertTrue(build.link_secrets(main, main))

    def test_a_second_build_does_not_get_the_lock(self):
        import tempfile
        from util.shell import acquire_build_lock
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "build.lock"
            first = acquire_build_lock(lock)
            self.assertIsNotNone(first)
            self.assertIsNone(acquire_build_lock(lock))
            first.close()
            second = acquire_build_lock(lock)
            self.assertIsNotNone(second)
            second.close()

    def test_the_link_is_ignored_so_the_worktree_can_be_removed(self):
        import subprocess
        import tempfile
        ignore = (Path(build.__file__).resolve().parent / ".gitignore").read_text()
        with tempfile.TemporaryDirectory() as folder:
            repository = Path(folder)
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            (repository / ".gitignore").write_text(ignore)
            (repository / "private").mkdir()
            (repository / "private/secrets").symlink_to(folder)  # What link_secrets makes
            result = subprocess.run(
                ["git", "-C", str(repository), "status", "--porcelain", "--ignored=no", "--", "private"],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(result.stdout, "")

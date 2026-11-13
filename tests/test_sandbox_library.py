"""Checks for the shell launchers and the library some of them share."""

import shutil
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIBRARY = PROJECT_ROOT / "app/lib/sandbox.sh"
INSTALLED_LIBRARY = "/usr/local/lib/arch-setup/sandbox.sh"
BASH = shutil.which("bash")


def _shell_scripts() -> list[Path]:
    scripts = [*PROJECT_ROOT.glob("app/*.sh"), *PROJECT_ROOT.glob("app/lib/*.sh")]
    scripts += PROJECT_ROOT.glob("config/**/*.sh")
    return sorted(scripts)


@unittest.skipUnless(BASH, "bash is required")
class ShellSyntaxTests(unittest.TestCase):
    def test_every_shell_script_parses(self) -> None:
        for script in _shell_scripts():
            with self.subTest(script=str(script.relative_to(PROJECT_ROOT))):
                result = subprocess.run(
                    [BASH, "-n", str(script)], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)


class SandboxLibraryUsageTests(unittest.TestCase):
    def test_launchers_only_call_functions_the_library_defines(self) -> None:
        import re

        defined = set(re.findall(r"^(sandbox_\w+)\(\)", LIBRARY.read_text(), re.M))
        self.assertTrue(defined)
        for script in PROJECT_ROOT.glob("app/*.sh"):
            text = script.read_text()
            called = set(re.findall(r"^\s*(sandbox_\w+)(?=[ \t\\]|$)", text, re.M))
            if not called:
                continue
            with self.subTest(script=script.name):
                self.assertEqual(called - defined, set())
                self.assertIn(f"source {INSTALLED_LIBRARY}\n", text)
                # The library must be loaded before its first use.
                self.assertLess(
                    text.index(f"source {INSTALLED_LIBRARY}"),
                    min(text.index(name) for name in called),
                )


@unittest.skipUnless(BASH, "bash is required")
class SandboxLibraryBehaviourTests(unittest.TestCase):
    def _run(self, body: str, env: dict[str, str] | None = None):
        script = f'set -euo pipefail\nsource "{LIBRARY}"\n{body}\n'
        return subprocess.run(
            [BASH, "-c", script],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", **(env or {})},
        )

    def test_session_check_names_the_app_and_stops(self) -> None:
        result = self._run('sandbox_require_session "Example"; echo reached')
        self.assertEqual(result.returncode, 1)
        self.assertIn("Example requires an active desktop session.", result.stderr)
        self.assertNotIn("reached", result.stdout)

    def test_command_binds_skip_missing_commands(self) -> None:
        result = self._run(
            "sandbox_command_binds bash arch-setup-no-such-command\n"
            'printf "%s\\n" "${command_binds[@]}"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.split(), ["--ro-bind", "/usr/bin/bash", "/usr/bin/bash"]
        )

    def test_share_binds_skip_missing_paths(self) -> None:
        result = self._run(
            "sandbox_share_binds /usr /arch-setup-no-such-path\n"
            'printf "%s\\n" "${share_binds[@]}"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["--ro-bind", "/usr", "/usr"])

    def test_every_function_succeeds_and_sets_its_array(self) -> None:
        # Under `set -e`, a helper whose last test is false must still return 0.
        result = self._run(
            "sandbox_gpu_binds; sandbox_hide_binds; sandbox_audio_binds\n"
            "sandbox_camera_binds; sandbox_system_bus_binds\n"
            "sandbox_command_binds; sandbox_share_binds\n"
            "sandbox_environment_args; sandbox_usr_binds bash; sandbox_etc_binds\n"
            "sandbox_namespace_args; sandbox_url_opener_binds\n"
            "for name in gpu_binds hide_binds audio_binds camera_binds "
            "system_bus_binds command_binds share_binds environment_args "
            "usr_binds etc_binds namespace_args url_opener_binds; do\n"
            '    declare -p "$name" >/dev/null\n'
            "done\n"
            "echo ok",
            env={"XDG_RUNTIME_DIR": "/arch-setup-no-such-runtime-dir"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")

    def test_usr_binds_expose_only_the_listed_commands(self) -> None:
        result = self._run(
            "sandbox_usr_binds bash env\n" 'printf "%s\\n" "${usr_binds[@]}"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:3], ["--ro-bind", "/usr/lib", "/usr/lib"])
        commands = [line for line in lines if line.startswith("/usr/bin/")]
        self.assertEqual(
            sorted(set(commands)), ["/usr/bin/bash", "/usr/bin/env", "/usr/bin/sh"]
        )

    def test_namespace_args_isolate_and_drop_privileges(self) -> None:
        result = self._run(
            'sandbox_namespace_args; printf "%s\\n" "${namespace_args[@]}"'
        )
        for expected in (
            "--unshare-pid", "--unshare-ipc", "--cap-drop", "ALL",
            "--new-session", "--die-with-parent",
        ):
            self.assertIn(expected, result.stdout.splitlines())


if __name__ == "__main__":
    unittest.main()

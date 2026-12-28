"""Checks for the shell launchers and the library some of them share."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIBRARY = PROJECT_ROOT / "config/app/lib/sandbox.sh"
INSTALLED_LIBRARY = "/usr/local/lib/x86-64-setup/sandbox.sh"
BASH = shutil.which("bash")


def _shell_scripts() -> list[Path]:
    scripts = [*PROJECT_ROOT.glob("app/*.sh"), *PROJECT_ROOT.glob("config/app/lib/*.sh")]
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
    def test_games_render_on_the_nvidia_gpu(self) -> None:
        for launcher in (
            "Steam/Steam.sh", "Proton/Proton.sh", "lib/standalone_emulator.sh",
        ):
            with self.subTest(launcher=launcher):
                text = (PROJECT_ROOT / "config/app" / launcher).read_text()
                self.assertIn("\nsandbox_nvidia_binds\n", text)
                # --dev mounts a new /dev over what was bound there before it.
                self.assertLess(text.index("--dev /dev "), text.index('"${nvidia_binds[@]}"'))

    def test_games_see_the_controllers_in_the_players_order(self) -> None:
        for launcher in ("Proton/Proton.sh", "RetroArch/RetroArch.sh", "lib/standalone_emulator.sh"):
            with self.subTest(launcher=launcher):
                text = (PROJECT_ROOT / "config/app" / launcher).read_text()
                self.assertIn("sandbox_input_binds", text)
                self.assertIn('device_binds+=("${input_binds[@]}")', text)
                self.assertNotIn("/dev/dri /dev/input", text)  # (/dev/input no longer bound as it is)
                self.assertLess(text.index("--dev /dev "), text.index('"${device_binds[@]}"'))

    def test_windows_games_get_the_players_pads_their_controllers_otherwise(self) -> None:
        text = (PROJECT_ROOT / "config/app/Proton/Proton.sh").read_text()
        self.assertIn('x86-64-setup-player-pads "${pad_order[@]}" "$$"', text)  # Its pads end with the sandbox
        self.assertLess(text.index('sandbox_pad_binds "${pad_devices[@]}"'), text.index("sandbox_input_binds  #"))
        self.assertIn("--setenv PROTON_NO_STEAMINPUT 0", text)  # (Under Wayland, Proton drops them without it)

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
            "sandbox_command_binds bash x86-64-setup-no-such-command\n"
            'printf "%s\\n" "${command_binds[@]}"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.split(), ["--ro-bind", "/usr/bin/bash", "/usr/bin/bash"]
        )

    def test_share_binds_skip_missing_paths(self) -> None:
        result = self._run(
            "sandbox_share_binds /usr /x86-64-setup-no-such-path\n"
            'printf "%s\\n" "${share_binds[@]}"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(), ["--ro-bind", "/usr", "/usr"])

    def test_every_function_succeeds_and_sets_its_array(self) -> None:
        # Under `set -e`, a helper whose last test is false must still return 0.
        result = self._run(
            "sandbox_gpu_binds; sandbox_nvidia_binds; sandbox_hide_binds; sandbox_audio_binds\n"
            "sandbox_camera_binds; sandbox_system_bus_binds\n"
            "sandbox_command_binds; sandbox_share_binds\n"
            "sandbox_environment_args; sandbox_usr_binds bash; sandbox_etc_binds\n"
            "sandbox_namespace_args; sandbox_url_opener_binds\n"
            "for name in gpu_binds nvidia_binds hide_binds audio_binds camera_binds "
            "system_bus_binds command_binds share_binds environment_args "
            "usr_binds etc_binds namespace_args url_opener_binds; do\n"
            '    declare -p "$name" >/dev/null\n'
            "done\n"
            "echo ok",
            env={"XDG_RUNTIME_DIR": "/x86-64-setup-no-such-runtime-dir"},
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


_BUS_TOOLS = ("dbus-daemon", "dbus-test-tool", "dbus-send", "xdg-dbus-proxy")


@unittest.skipUnless(
    BASH and all(shutil.which(tool) for tool in _BUS_TOOLS),
    "needs bash, dbus-daemon, dbus-test-tool, dbus-send and xdg-dbus-proxy",
)
class SessionBusProxyTests(unittest.TestCase):
    """sandbox_session_bus against a private bus (never the user's own).

    ``dbus-test-tool echo`` stands in for a desktop process such as KWin: it
    owns one name and answers any call on any object path.
    """

    SERVICE = "org.example.Desktop"

    def setUp(self) -> None:
        import tempfile

        self.runtime = tempfile.TemporaryDirectory(prefix="x86-64-setup-test-")
        self.addCleanup(self.runtime.cleanup)
        self.runtime_dir = Path(self.runtime.name)
        address = f"unix:path={self.runtime_dir}/bus"
        self.env = {
            "PATH": "/usr/bin:/bin",
            "XDG_RUNTIME_DIR": str(self.runtime_dir),
            "DBUS_SESSION_BUS_ADDRESS": address,
        }
        self._start(
            ["dbus-daemon", "--session", "--nofork", "--address", address],
            ready=self.runtime_dir / "bus",
        )
        self._start(["dbus-test-tool", "echo", "--session", f"--name={self.SERVICE}"])
        self._wait_for(lambda: self._owned(self.SERVICE), "the test service")

    def _start(self, command: list[str], ready: Path | None = None) -> None:
        process = subprocess.Popen(
            command,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        if ready is not None:
            self._wait_for(ready.exists, str(ready))

    def _wait_for(self, condition, what: str) -> None:
        import time

        deadline = time.monotonic() + 10
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.02)

    def _owned(self, name: str) -> bool:
        result = subprocess.run(
            ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
             "/org/freedesktop/DBus", "org.freedesktop.DBus.NameHasOwner",
             f"string:{name}"],
            env=self.env, capture_output=True, text=True,
        )
        return "boolean true" in result.stdout

    def _through_proxy(self, rules: str, body: str) -> subprocess.CompletedProcess:
        """Run ``body`` with the proxy's socket as its session bus."""
        script = (
            f'set -euo pipefail\nsource "{LIBRARY}"\n'
            f'sandbox_session_bus "Example" {rules}\n'
            # session_bus_binds is (--ro-bind <proxy socket> <bus path> ...).
            'export DBUS_SESSION_BUS_ADDRESS="unix:path=${session_bus_binds[1]}"\n'
            'call() { dbus-send --session --print-reply --dest="$1" "$2" "$3" '
            '>/dev/null 2>&1 && echo "allowed $2" || echo "refused $2"; }\n'
            f"{body}\n"
        )
        return subprocess.run(
            [BASH, "-c", script], env=self.env, capture_output=True, text=True
        )

    def test_object_rules_expose_one_object_of_a_process(self) -> None:
        result = self._through_proxy(
            f'$(sandbox_bus_object_rules {self.SERVICE} /allowed)',
            f"call {self.SERVICE} /allowed org.example.Method\n"
            f"call {self.SERVICE} /Scripting org.example.Method\n"
            "call org.example.NotListed /allowed org.example.Method",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.split("\n")[:3],
            ["allowed /allowed", "refused /Scripting", "refused /allowed"],
        )

    def test_talk_exposes_every_object_of_the_process(self) -> None:
        # The reason KWin, kded6 and plasmashell never get --talk.
        result = self._through_proxy(
            f"--talk={self.SERVICE}",
            f"call {self.SERVICE} /Scripting org.example.Method",
        )
        self.assertEqual(result.stdout.strip(), "allowed /Scripting", result.stderr)

    def test_names_can_only_be_owned_when_a_rule_allows_it(self) -> None:
        request = (
            "dbus-send --session --print-reply --dest=org.freedesktop.DBus "
            "/org/freedesktop/DBus org.freedesktop.DBus.RequestName "
            "string:{name} uint32:0 >/dev/null 2>&1 && echo owned || echo refused"
        )
        result = self._through_proxy(
            "'--own=org.example.App.*'",
            request.format(name="org.example.App.Tray") + "\n"
            + request.format(name="org.example.Other"),
        )
        self.assertEqual(result.stdout.split(), ["owned", "refused"], result.stderr)

    def test_proxy_and_its_directory_go_away_with_the_sandbox(self) -> None:
        result = self._through_proxy(
            "--talk=org.example.Nothing",
            'cat "$(dirname "${session_bus_binds[1]}")/pid"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        proxy_pid = int(result.stdout.strip())
        # The launcher shell held the only descriptor; it has exited.
        self._wait_for(
            lambda: not Path(f"/proc/{proxy_pid}").exists(), "the proxy to exit"
        )
        self._wait_for(
            lambda: not list(self.runtime_dir.glob("x86-64-setup-bus.*")),
            "the proxy directory to be removed",
        )

    def test_launcher_stops_without_a_session_bus(self) -> None:
        result = subprocess.run(
            [BASH, "-c", f'source "{LIBRARY}"\nsandbox_session_bus "Example"\necho reached'],
            env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": "/x86-64-setup-no-such-dir"},
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Example requires the user's session D-Bus.", result.stderr)
        self.assertNotIn("reached", result.stdout)


class SessionBusRuleTests(unittest.TestCase):
    """Static checks on the rule sets and on how launchers reach the bus."""

    # Each of these can start programs or scripts for whoever calls it.
    FORBIDDEN = (
        "org.freedesktop.systemd1", "org.kde.KWin", "org.kde.plasmashell",
        "org.kde.krunner", "org.kde.klauncher", "org.kde.kded6",
        "org.freedesktop.Flatpak", "org.kde.kglobalaccel",
    )
    # Names owned by KWin, kded6, plasmashell, PowerDevil and Dolphin: only
    # single objects of these processes may be exposed, never --talk.
    SHARED_PROCESS_NAMES = (
        "org.freedesktop.Notifications", "org.kde.StatusNotifierWatcher",
        "org.gtk.Settings", "org.freedesktop.ScreenSaver",
        "org.freedesktop.PowerManagement", "org.freedesktop.FileManager1",
    )
    # Launchers that deliberately keep the real bus, with the reason.
    UNFILTERED = {
        "VSCodium.sh": "an editor with the real home directory and a terminal",
    }

    def _texts(self) -> dict[str, str]:
        texts = {p.name: p.read_text() for p in PROJECT_ROOT.glob("app/*.sh")}
        texts["lib/sandbox.sh"] = LIBRARY.read_text()
        return texts

    def test_no_rule_grants_a_service_that_can_run_programs(self) -> None:
        import re

        for name, text in self._texts().items():
            for rule in re.findall(r"--(?:talk|own|see|call)=[\w.*-]+", text):
                target = rule.split("=", 1)[1]
                for forbidden in self.FORBIDDEN:
                    with self.subTest(file=name, rule=rule):
                        self.assertFalse(
                            target == forbidden or target.startswith(forbidden + "."),
                            f"{rule} exposes {forbidden}",
                        )

    def test_shared_desktop_processes_are_never_granted_with_talk(self) -> None:
        for name, text in self._texts().items():
            for shared in self.SHARED_PROCESS_NAMES:
                with self.subTest(file=name, name=shared):
                    self.assertNotIn(f"--talk={shared}\n", text)
                    self.assertNotIn(f"--talk={shared} ", text)

    @unittest.skipUnless(BASH, "bash is required")
    def test_desktop_rules_expose_single_objects_only(self) -> None:
        result = subprocess.run(
            [BASH, "-c", f'source "{LIBRARY}"\n'
             'printf "%s\\n" "${sandbox_bus_desktop_rules[@]}"'],
            capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rules = result.stdout.split()
        for shared in self.SHARED_PROCESS_NAMES:
            with self.subTest(name=shared):
                self.assertIn(f"--see={shared}", rules)
                calls = [r for r in rules if r.startswith(f"--call={shared}=")]
                self.assertTrue(calls)
                for call in calls:
                    self.assertRegex(call, r"=\*@/[\w/]+$")

    def test_only_the_listed_launchers_use_the_real_bus_socket(self) -> None:
        real_bus = '"$XDG_RUNTIME_DIR/bus" "'
        for script in sorted(PROJECT_ROOT.glob("app/*.sh")):
            text = script.read_text()
            if "bwrap" not in text or script.name in self.UNFILTERED:
                continue
            with self.subTest(script=script.name):
                self.assertNotIn(f"--ro-bind {real_bus}", text)
                self.assertNotIn(f"--bind {real_bus}", text)
                if "--ro-bind / /" in text or "--bind / /" in text:
                    # The whole runtime directory would be visible.
                    self.assertTrue(
                        "sandbox_private_runtime_dir" in text
                        or '--tmpfs "$XDG_RUNTIME_DIR"' in text,
                        "a launcher that binds / must hide $XDG_RUNTIME_DIR",
                    )


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(BASH, "bash is required")
class InputBindsTests(unittest.TestCase):
    """sandbox_input_binds on this machine's own /dev/input."""

    def _binds(self, controllers: str | None, pairs: str = "") -> list[str]:
        """pairs: the Joy-Con pairs' list's lines (none: no pair, whatever this machine has)."""
        listing = Path(self.enterContext(tempfile.TemporaryDirectory())) / "joycon-pairs"
        listing.write_text(pairs)
        env = {"PATH": "/usr/bin:/bin", "SANDBOX_JOYCON_PAIRS": str(listing)}
        if controllers is not None:
            env["X86_64_SETUP_CONTROLLERS"] = controllers
        result = subprocess.run(
            [BASH, "-c", f'set -euo pipefail\nsource "{LIBRARY}"\nsandbox_input_binds\nprintf "%s\\n" "${{input_binds[@]}}"'],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split("\n")[:-1]

    def setUp(self) -> None:
        self.events = sorted(Path("/dev/input").glob("event*"), key=lambda p: int(p.name[5:]))
        if len(self.events) < 2:
            self.skipTest("two input devices are needed")

    def test_fewer_than_two_controllers_get_the_real_input_devices(self) -> None:
        self.assertEqual(self._binds(None), ["--dev-bind", "/dev/input", "/dev/input"])
        self.assertEqual(self._binds(str(self.events[0])), ["--dev-bind", "/dev/input", "/dev/input"])
        self.assertEqual(self._binds("/dev/input/event9999:/not/a/device"), ["--dev-bind", "/dev/input", "/dev/input"])

    def test_two_controllers_come_first_in_the_players_order_every_other_device_after(self) -> None:
        first, second = str(self.events[1]), str(self.events[0])  # P1 is the higher numbered one
        binds = self._binds(f"{first}:{second}")
        self.assertEqual(binds[:2], ["--tmpfs", "/dev/input"])
        self.assertIn("SDL_JOYSTICK_DISABLE_UDEV", binds)
        pairs = {binds[i + 2]: binds[i + 1] for i, word in enumerate(binds) if word == "--dev-bind"}
        self.assertEqual((pairs["/dev/input/event0"], pairs["/dev/input/event1"]), (first, second))
        renumbered = sorted(src for dest, src in pairs.items() if dest.startswith("/dev/input/event"))
        self.assertEqual(renumbered, sorted(map(str, self.events)))  # Every device, each once
        self.assertEqual(len([d for d in pairs if d.startswith("/dev/input/event")]), len(self.events))


    def test_paired_joy_cons_are_hidden_their_pairs_controller_seen(self) -> None:
        if len(self.events) < 3:
            self.skipTest("three input devices are needed")
        combined, left, right = map(str, self.events[:3])
        pairs = f"{combined} {left} {right}\n"
        binds = self._binds(None, pairs)  # The real /dev/input: /dev/null in the halves' place
        self.assertEqual(binds[:3], ["--dev-bind", "/dev/input", "/dev/input"])
        self.assertIn(["--dev-bind", "/dev/null", left], [binds[i:i + 3] for i in range(len(binds))])
        self.assertIn(["--dev-bind", "/dev/null", right], [binds[i:i + 3] for i in range(len(binds))])
        others = [str(e) for e in self.events if str(e) not in (left, right)]
        if len(others) < 2:
            return
        binds = self._binds(f"{combined}:{others[1]}", pairs)  # Renumbered: the halves left out
        sources = [binds[i + 1] for i, word in enumerate(binds) if word == "--dev-bind"]
        self.assertNotIn(left, sources)
        self.assertNotIn(right, sources)
        self.assertEqual(sources[0], combined)


@unittest.skipUnless(BASH, "bash is required")
class PadBindsTests(unittest.TestCase):
    """sandbox_pad_binds on this machine's own /dev/input, with its own udev database."""

    def setUp(self) -> None:
        self.events = sorted(Path("/dev/input").glob("event*"), key=lambda p: int(p.name[5:]))
        if len(self.events) < 3:
            self.skipTest("three input devices are needed")
        self.udev = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _joystick(self, event: Path):
        number = (Path("/sys/class/input") / event.name / "dev").read_text().strip()
        (self.udev / f"c{number}").write_text("E:ID_INPUT=1\nE:ID_INPUT_JOYSTICK=1\n")

    def test_only_the_pads_of_the_controllers_every_other_device_at_its_own_name(self) -> None:
        pad, controller, other = self.events[:3]
        self._joystick(pad)
        self._joystick(controller)
        result = subprocess.run(
            [BASH, "-c", f'set -euo pipefail\nsource "{LIBRARY}"\nsandbox_pad_binds "$1"\nprintf "%s\\n" "${{input_binds[@]}}"',
             "bash", str(pad)],
            capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "SANDBOX_UDEV_DATA": str(self.udev)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        binds = result.stdout.split("\n")[:-1]
        self.assertEqual(binds[:2], ["--tmpfs", "/dev/input"])
        pairs = [binds[i + 1:i + 3] for i, word in enumerate(binds) if word == "--dev-bind"]
        self.assertIn([str(pad), str(pad)], pairs)
        self.assertIn([str(other), str(other)], pairs)
        self.assertNotIn(str(controller), [source for source, _ in pairs])
        self.assertTrue(all(source == target for source, target in pairs))  # Never renumbered

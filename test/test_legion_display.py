import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class LegionDisplayTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]
    script = project_root / "config/host/legion/home/.local/bin/display-tv"
    autostart = project_root / "config/host/legion/home/.config/autostart/legion-display-tv.desktop"

    def _load_script_module(self):
        loader = importlib.machinery.SourceFileLoader(
            "legion_display_tv_test", str(self.script)
        )
        spec = importlib.util.spec_from_loader(loader.name, loader)
        if spec is None:
            raise RuntimeError("Could not load display-tv test module")
        module = importlib.util.module_from_spec(spec)
        sys.modules[loader.name] = module
        try:
            loader.exec_module(module)
        finally:
            sys.modules.pop(loader.name, None)
        return module

    def _run_profile(self, outputs: list[dict[str, object]]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            fake_bin = temporary_path / "bin"
            fake_bin.mkdir()
            arguments_path = temporary_path / "arguments"
            doctor = fake_bin / "kscreen-doctor"
            doctor.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--json\" ]; then\n"
                f"  printf '%s' '{json.dumps({'outputs': outputs})}'\n"
                "else\n"
                f"  printf '%s\\n' \"$@\" > '{arguments_path}'\n"
                "fi\n"
            )
            doctor.chmod(0o755)
            systemctl = fake_bin / "systemctl"
            systemctl.write_text("#!/bin/sh\nexit 0\n")
            systemctl.chmod(0o755)

            environment = os.environ.copy()
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
            subprocess.run(
                [sys.executable, str(self.script)],
                check=True,
                env=environment,
            )

            return arguments_path.read_text().splitlines()

    def test_hdmi_tv_is_the_only_enabled_output(self) -> None:
        arguments = self._run_profile(
            [
                {"name": "eDP-1", "connected": True, "enabled": True},
                {"name": "HDMI-A-1", "connected": True, "enabled": False},
                {"name": "DP-1", "connected": True, "enabled": True},
            ]
        )

        self.assertEqual(
            arguments,
            [
                "output.eDP-1.disable",
                "output.HDMI-A-1.enable",
                "output.DP-1.disable",
            ],
        )

    def test_unplugged_tv_restores_the_internal_panel(self) -> None:
        arguments = self._run_profile(
            [
                {"name": "eDP-1", "connected": True, "enabled": False},
                {"name": "HDMI-A-1", "connected": False, "enabled": True},
                {"name": "DP-1", "connected": True, "enabled": True},
            ]
        )

        self.assertEqual(
            arguments,
            ["output.eDP-1.enable", "output.DP-1.disable"],
        )

    def test_recover_restarts_hdmi_then_leaves_the_tv_alone(self) -> None:
        display_tv = self._load_script_module()
        outputs = [
            display_tv.Output("eDP-1", connected=True, enabled=False),
            display_tv.Output("HDMI-A-1", connected=True, enabled=True),
        ]
        with (
            patch.object(display_tv, "_read_outputs", return_value=outputs),
            patch.object(display_tv.subprocess, "run") as run,
            patch.object(display_tv.time, "sleep"),
            patch.object(display_tv, "_apply_profile_and_repair", return_value=True) as profile,
        ):
            self.assertTrue(display_tv.recover())
        self.assertEqual(
            [c.args[0] for c in run.call_args_list],
            [
                ["kscreen-doctor", "output.eDP-1.enable"],
                ["kscreen-doctor", "output.HDMI-A-1.disable"],
                ["kscreen-doctor", "output.HDMI-A-1.enable"],
            ],
        )
        profile.assert_called_once_with(force_repair=True)

    def test_a_burst_of_flip_timeouts_is_one_recovery(self) -> None:
        display_tv = self._load_script_module()
        times = iter([0, 1, 2, 70])
        lines = [
            "[drm] [nvidia-drm] Infoframe changed on CRTC 0",
            "*ERROR* [nvidia-drm] [GPU ID 0x00000100] Flip event timeout on head 0",
            "*ERROR* [nvidia-drm] [GPU ID 0x00000100] Flip event timeout on head 0",
            "nv_flip == NULL",
            "*ERROR* [nvidia-drm] [GPU ID 0x00000100] Flip event timeout on head 0",
            "*ERROR* [nvidia-drm] [GPU ID 0x00000100] Flip event timeout on head 0",
        ]
        recoveries = list(display_tv.freezes(lines, clock=lambda: next(times)))
        self.assertEqual(len(recoveries), 2)

    def test_a_frozen_screen_restarts_the_hdmi_link(self) -> None:
        display_tv = self._load_script_module()
        journal = io.StringIO("*ERROR* [nvidia-drm] Flip event timeout on head 0\n")

        class Journal:
            stdout = journal

            def __enter__(self):
                return self

            def __exit__(self, *_):
                display_tv.stop_requested.set()

        with (
            patch.object(display_tv.subprocess, "Popen", return_value=Journal()) as popen,
            patch.object(display_tv.stop_requested, "wait", return_value=False),
            patch.object(display_tv, "recover") as recover,
        ):
            display_tv._watch_freezes()
        self.assertIn("--follow", popen.call_args.args[0])
        recover.assert_called_once_with()

    def test_coming_back_after_a_long_absence_restarts_the_hdmi_link(self) -> None:
        display_tv = self._load_script_module()
        idle_output = io.StringIO("away\nback\n")

        class Idle:
            stdout = idle_output

            def __enter__(self):
                return self

            def __exit__(self, *_):
                display_tv.stop_requested.set()

        with (
            patch.object(display_tv.subprocess, "Popen", return_value=Idle()) as popen,
            patch.object(display_tv.stop_requested, "wait", return_value=False),
            patch.object(display_tv, "recover") as recover,
        ):
            display_tv._watch_returns()
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "swayidle")
        self.assertIn(str(display_tv.AWAY_SECONDS), command)
        recover.assert_called_once_with()

    def test_the_tv_power_notifications_are_read(self) -> None:
        display_tv = self._load_script_module()
        lines = [
            "*SNPOWR0000000000000001\n",
            "*SNVOLU0000000000000055\n",
            "*SNPOWR0000000000000000\n",
            "*SAPOWRFFFFFFFFFFFFFFFF\n",
        ]
        self.assertEqual(list(display_tv.power_states(lines)), [True, False])

    def test_only_a_wake_from_standby_restarts_the_link(self) -> None:
        display_tv = self._load_script_module()
        power = display_tv.TvPower()
        self.assertFalse(power.woke(True))  # Heard as the watcher starts: the link was just set
        self.assertFalse(power.woke(True))
        self.assertFalse(power.woke(False))
        self.assertTrue(power.woke(True))
        power.dropped()  # The connection lost: the TV may have slept meanwhile
        self.assertTrue(power.woke(True))

    def test_the_tv_waking_restarts_the_hdmi_link(self) -> None:
        display_tv = self._load_script_module()

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def settimeout(self, _):
                pass

            def setsockopt(self, *_):
                pass

            def makefile(self, *_, **__):
                return io.StringIO(
                    "*SNPOWR0000000000000001\n*SNPOWR0000000000000000\n*SNPOWR0000000000000001\n"
                )

        with (
            patch.object(display_tv.socket, "create_connection", return_value=Connection()),
            patch.object(display_tv.stop_requested, "wait", return_value=False),
            patch.object(display_tv, "recover") as recover,
            patch.object(display_tv, "SoundbarFollower") as follower,
        ):
            display_tv._follow_tv("192.0.2.7", display_tv.TvPower())
        recover.assert_called_once_with()
        self.assertFalse(display_tv.tv_connected.is_set())
        follower.assert_called_once_with("192.0.2.7")
        follower.return_value.start.assert_called_once_with()
        follower.return_value.stop.assert_called_once_with()

    def test_the_rear_speakers_are_read_from_the_soundbar_s_reports(self) -> None:
        display_tv = self._load_script_module()
        lines = [
            "I/HdmiCecController( 3107): [R]:<Give Device Power Status> 50:8F",
            "I/HdmiCecController( 3107): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:03",
            "I/HdmiCecController( 3107): [S]:<Feature Abort> 05:00:A0:00",
            "I/HdmiCecController( 3107): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:07",
            "I/HdmiCecController( 3107): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:05",
            "I/HdmiCecController( 3107): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:01",
            "I/HdmiCecController( 3107): [R]:<Vendor Command With Id> 50:A0:12:34:56:B9:07:07",
        ]
        self.assertEqual(list(display_tv.rear_speaker_states(lines)), [False, True, False, False])

    def test_the_soundbar_follower_writes_the_tv_s_log_s_last_state(self) -> None:
        display_tv = self._load_script_module()
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            fake_bin = temporary_path / "bin"
            fake_bin.mkdir()
            calls = temporary_path / "calls"
            adb = fake_bin / "adb"
            adb.write_text(
                "#!/bin/sh\n"
                f"echo \"$*\" >> '{calls}'\n"
                "[ \"$1\" = connect ] && exit 0\n"
                "echo 'I/HdmiCecController( 1): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:03'\n"
                "echo 'I/HdmiCecController( 1): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:07'\n"
            )
            adb.chmod(0o755)
            state = temporary_path / "rear-speakers"

            class Server:
                def close(self):
                    pass

            with (
                patch.dict(os.environ, {"PATH": f"{fake_bin}:{os.environ['PATH']}"}),
                patch.object(display_tv, "REAR_SPEAKERS", state),
                patch.object(display_tv.socket, "create_connection", return_value=Server()),
            ):
                follower = display_tv.SoundbarFollower("192.0.2.26")
                follower.start()
                follower.thread.join(10)
                self.assertEqual(state.read_text(), "on\n")
                display_tv.write_rear_speakers(False)
                self.assertEqual(state.read_text(), "off\n")
            self.assertEqual(calls.read_text().splitlines(), [
                "connect 192.0.2.26:5555",
                "-s 192.0.2.26:5555 logcat -v brief -s HdmiCecController:I",
            ])

    def test_without_the_adb_server_no_adb_command_runs(self) -> None:
        display_tv = self._load_script_module()
        with (
            patch.object(display_tv.socket, "create_connection", side_effect=OSError("refused")),
            patch.object(display_tv.subprocess, "run") as run,
            patch.object(display_tv.subprocess, "Popen") as popen,
        ):
            follower = display_tv.SoundbarFollower("192.0.2.26")
            follower.start()
            follower.thread.join(10)
        run.assert_not_called()
        popen.assert_not_called()

    def test_the_tv_is_found_by_its_ip_control_port(self) -> None:
        display_tv = self._load_script_module()
        addresses = (
            "2: wlo1    inet 192.0.2.10/24 brd 192.0.2.255 scope global dynamic wlo1\n"
            "9: tun0    inet 100.64.0.1/32 scope global tun0\n"
        )
        with (
            patch.object(
                display_tv.subprocess, "run",
                return_value=subprocess.CompletedProcess([], 0, stdout=addresses),
            ),
            patch.object(display_tv, "_answers", side_effect=lambda host: host == "192.0.2.26"),
            tempfile.TemporaryDirectory() as net,
        ):
            display_tv.NET_ROOT = Path(net)
            (Path(net) / "wlo1/device").mkdir(parents=True)  # A card; tun0 has no device/
            self.assertEqual(  # The /24 searched, the VPN's /32 not
                display_tv._local_networks(), [display_tv.ipaddress.ip_network("192.0.2.0/24")]
            )
            self.assertEqual(display_tv.find_tv(), "192.0.2.26")

    def test_no_idle_restart_while_the_tv_reports_its_power(self) -> None:
        display_tv = self._load_script_module()

        class Idle:
            stdout = io.StringIO("away\nback\n")

            def __enter__(self):
                return self

            def __exit__(self, *_):
                display_tv.stop_requested.set()

        display_tv.tv_connected.set()
        with (
            patch.object(display_tv.subprocess, "Popen", return_value=Idle()),
            patch.object(display_tv.stop_requested, "wait", return_value=False),
            patch.object(display_tv, "recover") as recover,
        ):
            display_tv._watch_returns()
        recover.assert_not_called()

    def test_meta_shift_p_recovers_the_displays(self) -> None:
        entry = (
            self.project_root
            / "config/host/legion/home/.local/share/applications/legion-display-recover.desktop"
        ).read_text()
        self.assertIn("Exec=/usr/bin/python /home/max/.local/bin/display-tv --recover", entry)
        import build.ob_configure_display as display
        from util.testing import fake_build
        with fake_build() as build:
            display.setup_legion_display_shortcut("max")
            self.assertIn(
                "sudo -u max kwriteconfig6 --file kglobalshortcutsrc --group services "
                "--group legion-display-recover.desktop --key _launch 'Meta+Shift+P'",
                build.chroot_commands,
            )
        session = (self.project_root / "build/o_configure_session.py").read_text()
        self.assertIn(
            'if hostname == "legion":\n        display.setup_legion_display_shortcut(username)',
            session,
        )

    def test_autostart_runs_the_hotplug_watcher(self) -> None:
        desktop_entry = self.autostart.read_text()

        self.assertIn(
            "Exec=/usr/bin/python /home/max/.local/bin/display-tv --watch",
            desktop_entry,
        )
        self.assertIn("OnlyShowIn=KDE;", desktop_entry)

    def test_display_transition_requests_panel_repair(self) -> None:
        display_tv = self._load_script_module()

        with (
            patch.object(
                display_tv,
                "_apply_profile",
                return_value=display_tv.ProfileApplication(
                    success=True, changed=True
                ),
            ),
            patch.object(display_tv, "request_panel_repair") as repair,
        ):
            self.assertTrue(display_tv._apply_profile_and_repair())

        repair.assert_called_once_with()

    def test_hotplug_rechecks_panel_even_when_profile_needs_no_change(self) -> None:
        display_tv = self._load_script_module()

        with (
            patch.object(
                display_tv,
                "_apply_profile",
                return_value=display_tv.ProfileApplication(
                    success=True, changed=False
                ),
            ),
            patch.object(display_tv, "request_panel_repair") as repair,
        ):
            self.assertTrue(
                display_tv._apply_profile_and_repair(force_repair=True)
            )

        repair.assert_called_once_with()

    def test_panel_repair_failure_does_not_break_display_profile(self) -> None:
        display_tv = self._load_script_module()

        with (
            patch.object(
                display_tv,
                "_apply_profile",
                return_value=display_tv.ProfileApplication(
                    success=True, changed=True
                ),
            ),
            patch.object(display_tv, "request_panel_repair", return_value=False),
        ):
            self.assertTrue(display_tv._apply_profile_and_repair())

    def test_panel_repair_restarts_the_user_service(self) -> None:
        display_tv = self._load_script_module()

        with patch.object(display_tv.subprocess, "run") as run:
            self.assertTrue(display_tv.request_panel_repair())

        run.assert_called_once_with(
            [
                "systemctl",
                "--user",
                "restart",
                "x86-64-setup-plasma-panel.service",
            ],
            check=True,
        )

    def test_hotplug_events_are_debounced_until_the_stream_is_quiet(self) -> None:
        display_tv = self._load_script_module()
        stream = io.StringIO("event-1\nevent-2\n")
        display_tv.stop_requested.clear()

        with patch.object(
            display_tv.select,
            "select",
            side_effect=[([stream], [], []), ([stream], [], []), ([], [], [])],
        ):
            self.assertTrue(display_tv._wait_for_hotplug_quiet(stream))

        self.assertEqual(stream.read(), "")


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import patch

from util import live_network


class LiveNetworkTests(unittest.TestCase):
    def test_https_probe_counts_as_reachable(self) -> None:
        completed = live_network.subprocess.CompletedProcess([], 0, "", "")
        with (
            patch.object(live_network, "_command_available", return_value=True),
            patch.object(live_network.subprocess, "run", return_value=completed) as run,
        ):
            self.assertTrue(live_network._network_is_reachable())

        self.assertEqual(run.call_args.args[0][0], "curl")

    def test_skips_prompt_when_network_is_already_available(self) -> None:
        with (
            patch.object(live_network, "_network_is_reachable", return_value=True),
            patch.object(live_network, "_wifi_devices", return_value=[]),
            patch("builtins.input") as input_prompt,
        ):
            live_network.connect_live_wifi()

        input_prompt.assert_not_called()

    def test_rtw89_power_saving_is_off_even_when_already_online(self) -> None:
        with (
            patch.object(live_network, "_network_is_reachable", return_value=True),
            patch.object(live_network, "_wifi_devices", return_value=["wlan0", "wlan1"]),
            patch.object(
                live_network, "_wifi_driver",
                side_effect=lambda device: "rtw89_8852ce" if device == "wlan0" else "iwlwifi",
            ),
            patch.object(live_network, "_run_quiet") as run,
        ):
            live_network.connect_live_wifi()

        run.assert_called_once_with(("iw", "dev", "wlan0", "set", "power_save", "off"))

    def test_connects_using_prompted_credentials_without_shell_interpolation(self) -> None:
        completed = live_network.subprocess.CompletedProcess([], 0, "", "")
        with (
            patch.object(live_network, "_network_is_reachable", side_effect=(False, True)),
            patch.object(live_network, "_wifi_devices", return_value=["wlp1s0"]),
            patch.object(
                live_network,
                "_command_available",
                side_effect=lambda command: command != "nmcli",
            ),
            patch("builtins.input", return_value="Home WiFi"),
            patch.object(live_network.getpass, "getpass", return_value="secret password"),
            patch.object(live_network.subprocess, "run", return_value=completed) as run,
        ):
            live_network.connect_live_wifi()

        commands = [call.args[0] for call in run.call_args_list]
        connect_command = next(
            command for command in commands if command[:2] == ["iwctl", "--passphrase=secret password"]
        )
        self.assertEqual(
            connect_command,
            [
                "iwctl",
                "--passphrase=secret password",
                "station",
                "wlp1s0",
                "connect",
                "Home WiFi",
            ],
        )

    def test_connects_with_networkmanager_for_reserved_wifi_address(self) -> None:
        completed = live_network.subprocess.CompletedProcess([], 0, "", "")
        with (
            patch.object(live_network, "_network_is_reachable", side_effect=(False, True)),
            patch.object(live_network, "_wifi_devices", return_value=["wlp1s0"]),
            patch.object(live_network, "_command_available", return_value=True),
            patch("builtins.input", return_value="Home WiFi"),
            patch.object(live_network.getpass, "getpass", return_value="secret password"),
            patch.object(live_network.subprocess, "run", return_value=completed) as run,
        ):
            live_network.connect_live_wifi()

        commands = [call.args[0] for call in run.call_args_list]
        connect_command = next(
            command
            for command in commands
            if command[:5] == ["nmcli", "--wait", "30", "device", "wifi"]
        )
        self.assertEqual(
            connect_command,
            [
                "nmcli",
                "--wait",
                "30",
                "device",
                "wifi",
                "connect",
                "Home WiFi",
                "password",
                "secret password",
                "ifname",
                "wlp1s0",
                "name",
                "x86-64-setup-live-wlp1s0",
            ],
        )


if __name__ == "__main__":
    unittest.main()

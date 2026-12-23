import importlib
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from util.shell import PROJECT_ROOT
from util.testing import fake_build

hardware = importlib.import_module("build.la_configure_battery")
apple_metadata = importlib.import_module("build.lac_read_apple_metadata")
apple_battery = importlib.import_module("build.lad_setup_apple_battery")
apple_btf = importlib.import_module("build.lae_patch_apple_btf")
desktop_io = importlib.import_module("build.lb_configure_desktop_io")
legion_gpu = importlib.import_module("build.le_configure_legion_gpu")
logind = importlib.import_module("build.ld_configure_logind")


class HardwareTests(unittest.TestCase):
    def test_laptop_logind_suspends_on_lid_close_and_power_button(self) -> None:
        with fake_build() as build:
            root = build.root
            logind.setup_laptop_logind()

            config = (
                root / "etc/systemd/logind.conf.d/no-sleep.conf"
            ).read_text()

        self.assertIn("HandlePowerKey=suspend\n", config)
        self.assertIn("HandleLidSwitch=suspend\n", config)
        self.assertIn("HandleLidSwitchExternalPower=suspend\n", config)
        self.assertIn("HandleLidSwitchDocked=suspend\n", config)

    def test_macbook_logind_shuts_down_on_lid_close_and_power_button(self) -> None:
        with fake_build() as build:
            root = build.root
            logind.setup_macbook_logind()

            config = (
                root / "etc/systemd/logind.conf.d/no-sleep.conf"
            ).read_text()

        self.assertIn("HandlePowerKey=poweroff\n", config)
        self.assertIn("HandleSuspendKey=poweroff\n", config)
        self.assertIn("HandleLidSwitch=poweroff\n", config)
        self.assertIn("HandleLidSwitchExternalPower=poweroff\n", config)
        self.assertIn("HandleLidSwitchDocked=poweroff\n", config)

    def test_power_button_logind_suspends(self) -> None:
        with fake_build() as build:
            root = build.root
            logind.setup_power_button_logind()

            config = (
                root / "etc/systemd/logind.conf.d/power-button.conf"
            ).read_text()

        self.assertEqual(config, "[Login]\nHandlePowerKey=suspend\n")

    def test_macbook_installs_kernel_headers_with_core_packages(self) -> None:
        config_path = Path(__file__).parents[1] / "config/host/macbook/macbook.toml"
        with config_path.open("rb") as stream:
            packages = tomllib.load(stream)["packages"]

        self.assertIn("linux-cachyos-lts-headers", packages["core"])
        self.assertNotIn("linux-cachyos-lts-headers", packages["extra"])

    def test_objcopy_falls_back_to_binutils(self) -> None:
        def which(executable: str) -> str | None:
            return "/usr/bin/objcopy" if executable == "objcopy" else None

        with patch.object(apple_btf.shutil, "which", side_effect=which):
            self.assertEqual(apple_btf._find_objcopy(), "/usr/bin/objcopy")

    def test_objcopy_requires_a_supported_tool(self) -> None:
        with patch.object(apple_btf.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Neither llvm-objcopy"):
                apple_btf._find_objcopy()

    def test_btf_strip_runs_the_resolved_objcopy_on_each_module(self) -> None:
        with fake_build() as build:
            module_path = build.path(
                "/usr/lib/modules/6.1/updates/dkms/applesmc.ko"
            )
            module_path.parent.mkdir(parents=True)
            module_path.write_bytes(b"module")

            with patch.object(
                apple_btf, "_find_objcopy", return_value="/usr/bin/objcopy"
            ):
                apple_btf.strip_apple_dkms_btf()

        self.assertEqual(
            build.commands,
            [
                f"/usr/bin/objcopy --remove-section=.BTF "
                f"--remove-section=.BTF.base --remove-section=.BTF.ext {module_path}"
            ],
        )

    def test_finds_installed_and_dkms_module_copies(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            installed = root / "usr/lib/modules"
            dkms = root / "var/lib/dkms"
            (installed / "6.1-cachyos-lts/updates/dkms").mkdir(parents=True)
            (dkms / "applesmc-next/0.1.6/6.1-cachyos-lts/x86_64/module").mkdir(
                parents=True
            )
            installed_sbs = installed / "6.1-cachyos-lts/updates/dkms/sbs.ko.zst"
            dkms_applesmc = dkms / (
                "applesmc-next/0.1.6/6.1-cachyos-lts/x86_64/module/applesmc.ko.zst"
            )
            installed_sbs.write_bytes(b"installed")
            dkms_applesmc.write_bytes(b"built")

            self.assertEqual(
                apple_btf._find_apple_dkms_modules(installed, dkms),
                sorted([installed_sbs, dkms_applesmc]),
            )

    def test_kernel_and_headers_must_be_the_same_package_build(self) -> None:
        with fake_build() as build:

            def write_desc(package: str, build_date: str) -> None:
                desc = build.path(f"/var/lib/pacman/local/{package}-6.1-1/desc")
                desc.parent.mkdir(parents=True, exist_ok=True)
                desc.write_text(
                    f"%NAME%\n{package}\n\n"
                    "%VERSION%\n6.1-1\n\n"
                    f"%BUILDDATE%\n{build_date}\n"
                )

            write_desc("linux-cachyos-lts", "100")
            write_desc("linux-cachyos-lts-headers", "100")

            apple_metadata._verify_kernel_package_pair("linux-cachyos-lts")

            write_desc("linux-cachyos-lts-headers", "101")
            with self.assertRaisesRegex(RuntimeError, "BUILDDATE"):
                apple_metadata._verify_kernel_package_pair("linux-cachyos-lts")

    def test_apple_battery_depmod_targets_installed_kernel(self) -> None:
        with fake_build() as build:
            build.path("/usr/lib/modules/6.18.42-1-cachyos-lts").mkdir(parents=True)
            # The live USB kernel must not be selected just because it is the
            # kernel visible through uname inside arch-chroot.
            build.path("/usr/lib/modules/7.1.11-arch1-1").mkdir()

            with patch.object(
                apple_battery, "_verify_kernel_package_pair"
            ), patch.object(apple_battery, "strip_apple_dkms_btf"):
                hardware.setup_apple_battery("linux-cachyos-lts")

            self.assertEqual(
                build.chroot_commands,
                ["depmod -a 6.18.42-1-cachyos-lts", "mkinitcpio -P"],
            )

    def test_deck_battery_limit_uses_stable_hwmon_name(self) -> None:
        with fake_build() as build:
            hardware.setup_battery_charge_limit("deck")

            helper = build.path("/usr/local/libexec/x86-64-setup-battery-limit")
            service = build.path(
                "/etc/systemd/system/x86-64-setup-battery-limit.service"
            )
            self.assertIn("steamdeck_hwmon", helper.read_text())
            self.assertIn("max_battery_charge_level", helper.read_text())
            self.assertIn("80% battery charge limit", service.read_text())
            self.assertEqual(helper.stat().st_mode & 0o777, 0o755)
            self.assertEqual(
                build.chroot_commands,
                ["systemctl enable x86-64-setup-battery-limit.service"],
            )

    def test_legion_battery_limit_prefers_standard_abi_and_has_ideapad_fallback(
        self,
    ) -> None:
        with fake_build() as build:
            hardware.setup_battery_charge_limit("legion")

            helper = build.read("/usr/local/libexec/x86-64-setup-battery-limit")
            self.assertIn("charge_control_end_threshold", helper)
            self.assertIn("charge_types", helper)
            self.assertIn("charge_type", helper)
            self.assertIn("Long_Life", helper)
            self.assertIn("conservation_mode", helper)

    def test_tailscale_proton_route_dispatcher_is_installed_executable(self) -> None:
        with fake_build() as build:
            root = build.root
            desktop_io.setup_tailscale_proton_route()

            script = (
                root
                / "etc/NetworkManager/dispatcher.d/90-tailscale-proton-route"
            )
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertIn("LinuxBypassMark", script.read_text())
            self.assertIn("apply_family -4", script.read_text())
            self.assertIn("apply_family -6", script.read_text())

    def test_a_tailscale_left_without_a_state_starts_again_once_the_vpn_is_up(self) -> None:
        import subprocess
        import tempfile
        script = PROJECT_ROOT / "config/system/NetworkManager/dispatcher.d/90-tailscale-proton-route"
        for tailscale_exit, event, restarted in ((1, "up", True), (0, "up", False), (1, "down", False)):
            with self.subTest(tailscale_exit=tailscale_exit, event=event), tempfile.TemporaryDirectory() as folder:
                bin_dir, calls = Path(folder), Path(folder) / "calls"
                for name, body in (("ip", "exit 0"), ("tailscale", f"exit {tailscale_exit}"),
                                   ("systemctl", f'echo "$*" >> {calls}')):
                    (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
                    (bin_dir / name).chmod(0o755)
                subprocess.run(["bash", str(script), "proton0", event], check=True,
                               env={"PATH": f"{bin_dir}:/usr/bin:/bin"})
                said = calls.read_text() if calls.exists() else ""
                self.assertEqual("restart tailscaled.service" in said, restarted)

    def test_the_machines_own_networks_skip_proton_for_tailscale(self) -> None:
        # Through Proton, Tailscale relayed the legion's traffic to the desktop at about 1 MB/s
        import subprocess
        import tempfile
        script = PROJECT_ROOT / "config/system/NetworkManager/dispatcher.d/90-tailscale-proton-route"
        routes = ("10.42.0.0/24 dev enp6s0 proto kernel scope link src 10.42.0.2\n"
                  "192.168.2.0/24 dev wlo1 proto kernel scope link src 192.168.2.215\n"
                  "100.85.0.0/24 dev pvpnksintrf1 proto kernel scope link src 100.85.0.1\n")
        with tempfile.TemporaryDirectory() as folder:
            bin_dir, calls = Path(folder), Path(folder) / "calls"
            (bin_dir / "ip").write_text(
                "#!/bin/sh\n"
                f'echo "$*" >> {calls}\n'
                'case "$*" in *"route show table main scope link"*) printf "%b" "$ROUTES";; '
                '*"rule del"*) exit 1;; esac\n')
            (bin_dir / "ip").chmod(0o755)
            subprocess.run(["bash", str(script), "enp6s0", "up"], check=True,
                           env={"PATH": f"{bin_dir}:/usr/bin:/bin", "ROUTES": routes})
            added = [c for c in calls.read_text().splitlines() if "rule add" in c]
        self.assertEqual(added, ["-4 rule add priority 5100 to 10.42.0.0/24 lookup main",
                                 "-4 rule add priority 5100 to 192.168.2.0/24 lookup main"])

    def test_bt_dongle_is_kept_out_of_usb_autosuspend(self) -> None:
        with fake_build() as build:
            desktop_io.keep_bt_dongle_awake()
            rule = (
                build.root / "etc/udev/rules.d/61-bt-dongle-no-autosuspend.rules"
            ).read_text()

        self.assertIn('ATTR{idVendor}=="2357", ATTR{idProduct}=="0604"', rule)
        self.assertIn('ATTR{power/control}="on"', rule)

    def test_oddor_handbrake_gets_usbhid_and_is_a_joystick(self) -> None:
        with fake_build() as build:
            desktop_io.setup_oddor_handbrake()
            rule = (
                build.root / "etc/udev/rules.d/65-x86-64-setup-oddor-handbrake.rules"
            ).read_text()

        self.assertIn("echo 1021 1888 3 > /sys/bus/usb/drivers/usbhid/new_id", rule)
        self.assertIn('ENV{ID_INPUT_JOYSTICK}="1"', rule)

    def test_legion_runs_dynamic_boost_and_lets_the_user_set_the_power_mode(self) -> None:
        with fake_build() as build:
            legion_gpu.setup_dynamic_boost()
            legion_gpu.let_user_set_power_mode()
            rule = (build.root / "etc/tmpfiles.d/x86-64-setup-platform-profile.conf").read_text()

        self.assertTrue(any(c.endswith(" systemctl enable nvidia-powerd.service") for c in build.commands))
        self.assertIn("z /sys/firmware/acpi/platform_profile 0664 root max", rule)

    def test_desktop_and_legion_wifi_power_saving_is_disabled(self) -> None:
        for hostname in ("desktop", "legion"):
            with self.subTest(hostname), fake_build() as build:
                desktop_io.setup_wifi_powersave_off(hostname)
                config = (
                    build.root / "etc/NetworkManager/conf.d/90-wifi-powersave-off.conf"
                ).read_text()

            self.assertIn("[connection]\nwifi.powersave = 2\n", config)

    def test_ananicy_rule_keeps_qbittorrent_at_normal_io_priority(self) -> None:
        with fake_build() as build:
            root = build.root
            desktop_io.setup_ananicy_qbittorrent()

            rule = (
                root / "etc/ananicy.d/99-x86-64-setup-qbittorrent.rules"
            ).read_text()

        self.assertIn(
            '{ "name": "qbittorrent", "nice": 0, "sched": "normal", '
            '"ioclass": "best-effort", "ionice": 4 }',
            rule,
        )
        self.assertIn('"name": "qbittorrent-nox"', rule)



if __name__ == "__main__":
    unittest.main()

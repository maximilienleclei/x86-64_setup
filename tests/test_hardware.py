import importlib
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from util.testing import fake_build

hardware = importlib.import_module("step.la_configure_battery")
apple_metadata = importlib.import_module("step.lac_read_apple_metadata")
apple_battery = importlib.import_module("step.lad_setup_apple_battery")
apple_btf = importlib.import_module("step.lae_patch_apple_btf")
desktop_io = importlib.import_module("step.lb_configure_desktop_io")
logind = importlib.import_module("step.ld_configure_logind")


class HardwareTests(unittest.TestCase):
    def test_laptop_logind_suspends_on_lid_close_and_power_button(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                logind,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                logind._setup_laptop_logind()

            config = (
                root / "etc/systemd/logind.conf.d/no-sleep.conf"
            ).read_text()

        self.assertIn("HandlePowerKey=suspend\n", config)
        self.assertIn("HandleLidSwitch=suspend\n", config)
        self.assertIn("HandleLidSwitchExternalPower=suspend\n", config)
        self.assertIn("HandleLidSwitchDocked=suspend\n", config)

    def test_macbook_logind_shuts_down_on_lid_close_and_power_button(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                logind,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                logind._setup_macbook_logind()

            config = (
                root / "etc/systemd/logind.conf.d/no-sleep.conf"
            ).read_text()

        self.assertIn("HandlePowerKey=poweroff\n", config)
        self.assertIn("HandleSuspendKey=poweroff\n", config)
        self.assertIn("HandleLidSwitch=poweroff\n", config)
        self.assertIn("HandleLidSwitchExternalPower=poweroff\n", config)
        self.assertIn("HandleLidSwitchDocked=poweroff\n", config)

    def test_power_button_logind_suspends(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                logind,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                logind._setup_power_button_logind()

            config = (
                root / "etc/systemd/logind.conf.d/power-button.conf"
            ).read_text()

        self.assertEqual(config, "[Login]\nHandlePowerKey=suspend\n")

    def test_macbook_installs_kernel_headers_with_core_packages(self) -> None:
        config_path = Path(__file__).parents[1] / "config/host/macbook.toml"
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
                apple_btf._strip_apple_dkms_btf()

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
            ), patch.object(apple_battery, "_strip_apple_dkms_btf"):
                hardware._setup_apple_battery("linux-cachyos-lts")

            self.assertEqual(
                build.chroot_commands,
                ["depmod -a 6.18.42-1-cachyos-lts", "mkinitcpio -P"],
            )

    def test_deck_battery_limit_uses_stable_hwmon_name(self) -> None:
        with fake_build() as build:
            hardware._setup_battery_charge_limit("deck")

            helper = build.path("/usr/local/libexec/arch-setup-battery-limit")
            service = build.path(
                "/etc/systemd/system/arch-setup-battery-limit.service"
            )
            self.assertIn("steamdeck_hwmon", helper.read_text())
            self.assertIn("max_battery_charge_level", helper.read_text())
            self.assertIn("80% battery charge limit", service.read_text())
            self.assertEqual(helper.stat().st_mode & 0o777, 0o755)
            self.assertEqual(
                build.chroot_commands,
                ["systemctl enable arch-setup-battery-limit.service"],
            )

    def test_legion_battery_limit_prefers_standard_abi_and_has_ideapad_fallback(
        self,
    ) -> None:
        with fake_build() as build:
            hardware._setup_battery_charge_limit("legion")

            helper = build.read("/usr/local/libexec/arch-setup-battery-limit")
            self.assertIn("charge_control_end_threshold", helper)
            self.assertIn("charge_types", helper)
            self.assertIn("charge_type", helper)
            self.assertIn("Long_Life", helper)
            self.assertIn("conservation_mode", helper)

    def test_external_wifi_rule_is_written_to_the_build_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                desktop_io,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                desktop_io._disable_external_wifi()

            config = (
                root / "etc/NetworkManager/conf.d/61-disable-edimax-wifi.conf"
            ).read_text()
            self.assertIn("[keyfile]", config)
            self.assertIn(
                "unmanaged-devices=mac:74:DA:38:F6:C9:1A;",
                config,
            )

    def test_tailscale_proton_route_dispatcher_is_installed_executable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                desktop_io,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                desktop_io._setup_tailscale_proton_route()

            script = (
                root
                / "etc/NetworkManager/dispatcher.d/90-tailscale-proton-route"
            )
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertIn("LinuxBypassMark", script.read_text())
            self.assertIn("apply_family -4", script.read_text())
            self.assertIn("apply_family -6", script.read_text())

    def test_ananicy_rule_keeps_qbittorrent_at_normal_io_priority(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                desktop_io,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                desktop_io._setup_ananicy_qbittorrent()

            rule = (
                root / "etc/ananicy.d/99-arch-setup-qbittorrent.rules"
            ).read_text()

        self.assertIn(
            '{ "name": "qbittorrent", "nice": 0, "sched": "normal", '
            '"ioclass": "best-effort", "ionice": 4 }',
            rule,
        )
        self.assertIn('"name": "qbittorrent-nox"', rule)

    def test_external_autosuspend_rule_is_written_to_the_build_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                desktop_io,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                desktop_io._disable_external_autosuspend()

            rule = (
                root / "etc/udev/rules.d/63-disable-edimax-autosuspend.rules"
            ).read_text()
            self.assertIn('ATTR{idVendor}=="7392"', rule)
            self.assertIn('ATTR{idProduct}=="a611"', rule)
            self.assertIn('ATTR{power/control}="on"', rule)


if __name__ == "__main__":
    unittest.main()

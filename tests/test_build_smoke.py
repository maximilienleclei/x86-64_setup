"""Run the configuration steps for every host against a fake build root.

Nothing is installed and no command runs (see ``util/testing.py``). The test
catches what unit tests of single functions miss: a step that crashes on one
host, a launcher that points at a command no step installs, and so on.

If a step starts reading a file that pacstrap or a package would normally
have put into the build root, this test fails with FileNotFoundError: create
that file in ``_seed_build_root`` below.
"""

import importlib
import os
import re
import shutil
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import step
from config.apps import launcher_packages
from config.hosts import HOSTS
from config.loader import load_config
from util.testing import FakeBuild, fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]

brave = importlib.import_module("step.nc_setup_brave")
dolphin_places = importlib.import_module("step.of_configure_dolphin_places")


def _seed_build_root(build: FakeBuild, config) -> None:
    """Create the files that earlier steps and packages normally provide."""
    home = build.home(config.username)
    home.mkdir(parents=True)

    # Step m copies home_file/ with `cp`, which the fake build only records.
    shutil.copytree(PROJECT_ROOT / "home_file/all", home, dirs_exist_ok=True)
    host_files = PROJECT_ROOT / "home_file" / config.hostname
    if host_files.exists():
        shutil.copytree(host_files, home, dirs_exist_ok=True)

    def write(path: str, content: str = "") -> None:
        target = build.path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    write("/usr/share/color-schemes/BreezeDark.colors", "[Colors:Window]\n")
    write("/etc/pam.d/sddm", "auth include system-login\n")
    write("/usr/share/tlp/bat.d/60-macbook", "readonly BATDRV_APPLESMC_MD=1\n")

    # xkeyboard-config (step lc appends a layout variant).
    write("/usr/share/xkeyboard-config-2/symbols/us", "// us\n")
    write(
        "/usr/share/xkeyboard-config-2/rules/evdev.xml",
        "<xkbConfigRegistry><layoutList><layout><configItem><name>us</name>"
        "</configItem><variantList/></layout></layoutList></xkbConfigRegistry>",
    )
    build.path("/usr/share/X11").mkdir(parents=True)
    os.symlink("/usr/share/xkeyboard-config-2", build.path("/usr/share/X11/xkb"))

    # Installed kernel, its headers and DKMS modules (MacBook battery driver).
    kernel = config.kernel
    for package in (kernel, f"{kernel}-headers"):
        write(
            f"/var/lib/pacman/local/{package}-1.0-1/desc",
            f"%NAME%\n{package}\n\n%VERSION%\n1.0-1\n\n%BUILDDATE%\n1\n",
        )
    release = "6.1.0" + kernel.removeprefix("linux")
    write(f"/usr/lib/modules/{release}/updates/dkms/applesmc.ko", "module")


def _run_configuration_steps(config) -> None:
    """Call the same steps as build.py, minus disk, pacstrap and packages."""
    host = config.hostname
    step.e_enable_persistence_service()
    step.g_setup_user(
        config.username,
        "password-hash",
        generate_ssh_key=False,
        ssh_key_comment="smoke",
    )
    step.i_enable_services(config.username, host)
    step.j_configure_system(host)
    step.k_configure_gpu(config.gpu_env_vars)
    step.l_configure_hardware(host, config.kernel)
    step.m_copy_home_files(config.username, host)
    step.n_setup_apps(
        config.username,
        host,
        config.volume_storage,
        config.main_disk_name,
        config.apollo_output_name,
    )
    step.o_configure_session(
        config.username,
        host,
        config.main_disk,
        "NVMe_SSD_TEST",
        config.dolphin_show_nextcloud,
        config.default_session,
    )
    step.p_setup_storage(config.volume_storage, config.main_disk_name, config.username)
    step.q_setup_drivers(host)


def _offline(*args, **kwargs):
    raise URLError("the smoke test never uses the network")


@contextmanager
def _built_host(host: str):
    """Yield ``(build, config)`` after applying every step for ``host``."""
    with (
        fake_build() as build,
        patch.object(brave, "urlopen", _offline),
        patch.object(dolphin_places, "_device_uuid", return_value="0000-TEST"),
    ):
        config = load_config(host)
        config.hostname = host
        _seed_build_root(build, config)
        _run_configuration_steps(config)
        yield build, config


class BuildSmokeTests(unittest.TestCase):
    def test_configuration_steps_run_for_every_host(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, config):
                self.assertTrue(build.path("/etc/hostname").is_file())
                self.assertTrue(build.path("/usr/local/bin/brave").is_file())
                bluetooth = build.path("/etc/bluetooth/main.conf")
                stereo = build.home(config.username) / (
                    ".config/wireplumber/wireplumber.conf.d/"
                    "51-bose-stereo.conf"
                )
                self.assertIn("custom.bose-stereo", stereo.read_text())
                self.assertTrue((build.home(config.username) / (
                    ".local/share/wireplumber/scripts/bose-stereo.lua"
                )).is_file())
                if host == "desktop":
                    self.assertIn("ControllerMode = bredr", bluetooth.read_text())
                else:
                    self.assertFalse(bluetooth.exists())

    def test_files_sourced_by_installed_commands_are_installed(self) -> None:
        """A launcher that loads a shared shell library must find it."""
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, config):
                for command in build.path("/usr/local/bin").iterdir():
                    if not command.is_file():
                        continue
                    try:
                        text = command.read_text()
                    except UnicodeDecodeError:
                        continue
                    for sourced in re.findall(
                        r"^(?:source|\.)\s+(/\S+)", text, re.MULTILINE
                    ):
                        self.assertTrue(
                            build.path(sourced).is_file(),
                            f"{command.name} sources {sourced}, "
                            f"which no step installs on {host}",
                        )

    def test_every_launcher_command_is_installed(self) -> None:
        """Each Exec=/usr/local/bin/<command> must exist after the build."""
        optional = launcher_packages()
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, config):
                installed = set(config.packages.core) | set(config.packages.extra)
                home = build.home(config.username)
                entries = [
                    *home.glob(".local/share/applications/*.desktop"),
                    *home.glob(".config/autostart/*.desktop"),
                    *home.glob(".local/share/dbus-1/services/*.service"),
                    *home.glob(".config/systemd/user/*.service"),
                ]
                for entry in entries:
                    package = optional.get(entry.stem)
                    if package is not None and package not in installed:
                        continue  # step m deletes this launcher on this host
                    for command in re.findall(
                        r"^Exec(?:Start)?=/usr/local/bin/([\w.-]+)",
                        entry.read_text(),
                        re.MULTILINE,
                    ):
                        self.assertTrue(
                            build.path(f"/usr/local/bin/{command}").is_file(),
                            f"{entry.name} runs /usr/local/bin/{command}, "
                            f"which no step installs on {host}",
                        )


if __name__ == "__main__":
    unittest.main()

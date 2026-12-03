import importlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

from util.shell import CommandError
from util.testing import fake_build


h_install_packages = importlib.import_module("step.h_install_packages")


def _patched_package(name: str):
    return next(
        package
        for package in h_install_packages._PATCHED_PACKAGES
        if package.name == name
    )


class PackageInstallTests(unittest.TestCase):
    def test_kio_disables_global_lto_for_jobserver_crash(self) -> None:
        recipe = Path(__file__).parents[1] / "package/kio/PKGBUILD.in"
        result = subprocess.run(
            ["bash", "-c", 'source "$1"; printf "%s\\n" "${options[@]}"', "bash", str(recipe)],
            check=True, capture_output=True, text=True,
        )
        self.assertIn("!lto", result.stdout.splitlines())

    def test_makepkg_retries_every_download_error(self) -> None:
        with fake_build() as build:
            h_install_packages._install_makepkg_download_retry()
            path = build.path("/etc/makepkg.conf.d/x86-64-setup-download-retry.conf")
            result = subprocess.run(
                ["bash", "-c", 'source "$1"; printf "%s\\n" "${DLAGENTS[@]}"', "bash", str(path)],
                check=True, capture_output=True, text=True,
            )
        agents = dict(line.split("::", 1) for line in result.stdout.splitlines())
        self.assertEqual(set(agents), {"file", "ftp", "http", "https", "rsync", "scp"})
        for protocol in ("ftp", "http", "https"):
            self.assertIn("--retry-all-errors", agents[protocol])
            self.assertIn("-o %o %u", agents[protocol])

    def test_download_retry_is_installed_before_any_build(self) -> None:
        with (
            patch.object(h_install_packages, "_install_makepkg_download_retry") as retry,
            patch.object(h_install_packages, "_mount_cache_dirs", side_effect=RuntimeError("stop")),
        ):
            with self.assertRaises(RuntimeError):
                h_install_packages.h_install_packages([], "max")
        retry.assert_called_once_with()

    def test_azahar_is_excluded_from_normal_paru_install(self) -> None:
        with (
            patch.object(h_install_packages, "_install_makepkg_download_retry"),
            patch.object(h_install_packages, "_mount_cache_dirs"),
            patch.object(h_install_packages, "chroot"),
            patch.object(h_install_packages, "_install_azahar_build_toolchain"),
            patch.object(h_install_packages, "_paru_install") as paru,
            patch.object(h_install_packages, "install_azahar") as azahar,
            patch.object(h_install_packages, "_install_supported_protonvpn_stack"),
            patch.object(h_install_packages, "_install_qca_openssl_compatibility_package"),
            patch.object(h_install_packages, "_install_patched_packages"),
        ):
            packages = ["retroarch", "libretro-azahar-git", "azahar-git"]
            h_install_packages.h_install_packages(packages, "max")
            paru.assert_called_once_with(["retroarch"], "max")
            azahar.assert_called_once_with("max", paru)
            self.assertEqual(packages, ["retroarch", "libretro-azahar-git", "azahar-git"])

    def test_a_package_with_its_own_recipe_is_built_from_it_not_the_aur(self) -> None:
        with (
            patch.object(h_install_packages, "_install_makepkg_download_retry"),
            patch.object(h_install_packages, "_mount_cache_dirs"),
            patch.object(h_install_packages, "chroot"),
            patch.object(h_install_packages, "_paru_install") as paru,
            patch.object(h_install_packages, "install_local_package") as local,
            patch.object(h_install_packages, "install_proton_drive"),
            patch.object(h_install_packages, "_install_azahar_build_toolchain"),
            patch.object(h_install_packages, "_install_supported_protonvpn_stack"),
            patch.object(h_install_packages, "_install_qca_openssl_compatibility_package"),
            patch.object(h_install_packages, "_install_patched_packages"),
        ):
            h_install_packages.h_install_packages(
                ["retroarch", "applesmc-next-dkms", "proton_drive"], "max",
            )
        paru.assert_called_once_with(["retroarch"], "max")
        recipe = h_install_packages.RECIPES / "applesmc-next-dkms"
        local.assert_called_once_with(
            "applesmc-next-dkms", "max", recipe,
            h_install_packages.fingerprint({"recipe": recipe}),
        )

    def test_no_recipe_skips_a_checksum(self) -> None:
        for recipe in sorted(h_install_packages.RECIPES.glob("*/PKGBUILD")):
            with self.subTest(recipe=recipe.parent.name):
                self.assertNotIn("SKIP", recipe.read_text())

    def test_azahar_uses_matching_arch_rust_and_llvm_packages(self) -> None:
        with patch.object(h_install_packages, "chroot") as chroot:
            h_install_packages._install_azahar_build_toolchain()

        self.assertEqual(
            chroot.call_args_list,
            [
                call(
                    "pacman -S --noconfirm extra/llvm-libs extra/rust"
                ),
                call("rustc --version"),
            ],
        )

    def test_paru_does_not_retry_package_build_failures(self) -> None:
        failed_build = SimpleNamespace(
            returncode=1,
            output="==> ERROR: A failure occurred in check()",
        )
        with tempfile.TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with (
                patch.object(h_install_packages, "configure_gpg_keyserver"),
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot"),
                patch.object(
                    h_install_packages,
                    "chroot_user",
                    side_effect=[SimpleNamespace(returncode=0), failed_build],
                ) as chroot_user,
            ):
                with self.assertRaises(CommandError) as error:
                    h_install_packages._paru_install(["example-package"], "max")

        self.assertEqual(error.exception.returncode, 1)
        self.assertEqual(chroot_user.call_count, 2)

    def test_paru_retries_keyserver_failures(self) -> None:
        keyserver_failure = SimpleNamespace(
            returncode=1,
            output="gpg: keyserver receive failed: No data",
        )
        with tempfile.TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with (
                patch.object(
                    h_install_packages,
                    "configure_gpg_keyserver",
                ) as configure_keyserver,
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot"),
                patch.object(
                    h_install_packages,
                    "chroot_user",
                    side_effect=[
                        SimpleNamespace(returncode=0),
                        keyserver_failure,
                        SimpleNamespace(returncode=0),
                        SimpleNamespace(returncode=0),
                    ],
                ) as chroot_user,
            ):
                h_install_packages._paru_install(["example-package"], "max")

        self.assertEqual(configure_keyserver.call_count, 2)
        self.assertEqual(chroot_user.call_count, 4)

    def test_package_install_prepares_paru_state_directory(self) -> None:
        with (
            patch.object(h_install_packages, "_install_makepkg_download_retry"),
            patch.object(h_install_packages, "_mount_cache_dirs"),
            patch.object(h_install_packages, "chroot") as chroot,
            patch.object(h_install_packages, "_paru_install"),
            patch.object(h_install_packages, "_install_supported_protonvpn_stack"),
            patch.object(
                h_install_packages,
                "_install_qca_openssl_compatibility_package",
            ),
            patch.object(h_install_packages, "_install_patched_packages"),
        ):
            h_install_packages.h_install_packages([], "max")

        chroot.assert_any_call("mkdir -p /home/max/.local/state")
        chroot.assert_any_call(
            "chown -R max:max /home/max/.cache/paru/clone "
            "/home/max/.cache/pip /home/max/.local/state"
        )

    def test_qca_package_recipe_contains_default_provider_fix(self) -> None:
        package_dir = Path(__file__).parent.parent / "package/qca-qt6"
        pkgbuild = (package_dir / "PKGBUILD").read_text()
        patch_text = (
            package_dir / "qca-qt6-openssl-default-provider.patch"
        ).read_text()

        self.assertIn("pkgname=qca-qt6", pkgbuild)
        self.assertIn("pkgrel=8.1", pkgbuild)
        self.assertIn("qca-qt6-openssl-default-provider.patch", pkgbuild)
        self.assertIn('OSSL_PROVIDER_try_load(nullptr, "default", 1);', patch_text)
        self.assertNotIn("SKIP", pkgbuild)

    def test_qca_compatibility_build_copies_and_installs_local_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "PKGBUILD").write_text("pkgname=qca-qt6\n")
            build_root = root / "build"

            with (
                patch.object(h_install_packages, "_QCA_PACKAGE_SOURCE", source),
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot") as chroot,
                patch.object(h_install_packages, "chroot_user") as chroot_user,
                patch.object(h_install_packages.shutil, "rmtree") as rmtree,
                patch.object(
                    h_install_packages,
                    "_qca_compatibility_package_is_needed",
                    return_value=True,
                ),
            ):
                h_install_packages._install_qca_openssl_compatibility_package("max")

            target = build_root / "var/tmp/x86-64-setup-qca-qt6"
            self.assertEqual((target / "PKGBUILD").read_text(), "pkgname=qca-qt6\n")
            chroot.assert_any_call("chown -R max:max /var/tmp/x86-64-setup-qca-qt6")
            chroot.assert_any_call(
                "sh -c 'pacman -U --noconfirm "
                "/var/tmp/x86-64-setup-qca-qt6/qca-qt6-*.pkg.tar.zst'"
            )
            rmtree.assert_called_once_with(target, ignore_errors=True)
            chroot_user.assert_called_once_with(
                "cd /var/tmp/x86-64-setup-qca-qt6 && "
                "makepkg --cleanbuild --syncdeps --noconfirm",
                "max",
            )

    def test_qca_compatibility_build_skips_newer_distribution_package(self) -> None:
        with patch.object(
            h_install_packages,
            "chroot",
            return_value=type("Result", (), {"returncode": 1})(),
        ) as chroot:
            self.assertFalse(h_install_packages._qca_compatibility_package_is_needed())

        chroot.assert_called_once()
        self.assertIn("2.3.10-8.1", chroot.call_args.args[0])

    def test_plasma_nm_patch_and_upgrade_hook_are_setup_assets(self) -> None:
        package_dir = Path(__file__).parent.parent / "package/plasma-nm"
        patch_text = (
            package_dir / "plasma-nm-ignore-dummy-killswitch.patch"
        ).read_text()
        hook_text = (package_dir / "90-x86-64-setup-plasma-nm.hook").read_text()
        pkgbuild = (package_dir / "PKGBUILD.in").read_text()

        self.assertIn("NetworkManager::Device::Dummy", patch_text)
        self.assertIn("NetworkManager::ActiveConnection::Activated", patch_text)
        self.assertIn("Target = plasma-nm", hook_text)
        self.assertIn("x86-64-setup-patch-plasma-nm --hook", hook_text)
        self.assertIn("@SOURCE_SHA256@", pkgbuild)
        self.assertIn("-DBUILD_OPENCONNECT=OFF", pkgbuild)

    def test_plasma_nm_patch_install_copies_assets_and_builds_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "plasma-nm"
            source.mkdir()
            for name in (
                "PKGBUILD.in",
                "x86-64-setup-patch-plasma-nm",
                "plasma-nm-ignore-dummy-killswitch.patch",
                "90-x86-64-setup-plasma-nm.hook",
            ):
                (source / name).write_text(name)
            build_root = root / "build"

            with (
                patch.object(h_install_packages, "_PATCHED_PACKAGE_ROOT", root),
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot") as chroot,
            ):
                h_install_packages._install_patched_package(
                    _patched_package("plasma-nm"), "max"
                )

            self.assertEqual(
                (build_root / "usr/share/x86-64-setup/plasma-nm/PKGBUILD.in").read_text(),
                "PKGBUILD.in",
            )
            self.assertEqual(
                (build_root / "etc/x86-64-setup/plasma-nm.conf").read_text(),
                "BUILD_USER=max\n",
            )
            self.assertEqual(
                (build_root / "usr/local/sbin/x86-64-setup-patch-plasma-nm").read_text(),
                "x86-64-setup-patch-plasma-nm",
            )
            self.assertEqual(
                (
                    build_root / "usr/local/sbin/x86-64-setup-patch-plasma-nm"
                ).stat().st_mode
                & 0o777,
                0o755,
            )
            chroot.assert_any_call(
                "pacman -S --needed --noconfirm extra-cmake-modules"
            )
            chroot.assert_any_call(
                "/usr/local/sbin/x86-64-setup-patch-plasma-nm --initial"
            )

    def test_kio_capacity_bar_patch_and_upgrade_hook_are_setup_assets(self) -> None:
        package_dir = Path(__file__).parent.parent / "package/kio"
        patch_text = (package_dir / "kio-capacitybar-blue.patch").read_text()
        hook_text = (package_dir / "90-x86-64-setup-kio.hook").read_text()
        helper_text = (package_dir / "x86-64-setup-patch-kio").read_text()
        pkgbuild = (package_dir / "PKGBUILD.in").read_text()

        self.assertIn("QPalette::HighlightedText", patch_text)
        self.assertIn(
            "+                capacityFgColor = selectedAndActive ?",
            patch_text,
        )
        self.assertIn("Target = kio", hook_text)
        self.assertIn("x86-64-setup-patch-kio --hook", hook_text)
        self.assertIn("plasma-xdg-desktop-portal-kde.service", helper_text)
        self.assertIn("systemctl --user restart", helper_text)
        self.assertIn("@KDE_DIRVER@", pkgbuild)
        self.assertIn("@SOURCE_SHA256@", pkgbuild)

    def test_kio_capacity_bar_patch_install_copies_assets_and_builds_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "kio"
            source.mkdir()
            for name in (
                "PKGBUILD.in",
                "x86-64-setup-patch-kio",
                "kio-capacitybar-blue.patch",
                "90-x86-64-setup-kio.hook",
            ):
                (source / name).write_text(name)
            build_root = root / "build"

            with (
                patch.object(h_install_packages, "_PATCHED_PACKAGE_ROOT", root),
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot") as chroot,
            ):
                h_install_packages._install_patched_package(
                    _patched_package("kio"), "max"
                )

            self.assertEqual(
                (build_root / "usr/share/x86-64-setup/kio/PKGBUILD.in").read_text(),
                "PKGBUILD.in",
            )
            self.assertEqual(
                (build_root / "etc/x86-64-setup/kio.conf").read_text(),
                "BUILD_USER=max\n",
            )
            self.assertEqual(
                (build_root / "usr/local/sbin/x86-64-setup-patch-kio").read_text(),
                "x86-64-setup-patch-kio",
            )
            self.assertEqual(
                (build_root / "usr/local/sbin/x86-64-setup-patch-kio").stat().st_mode
                & 0o777,
                0o755,
            )
            chroot.assert_any_call(
                "pacman -S --needed --noconfirm "
                "doxygen extra-cmake-modules kdoctools qt6-tools"
            )
            chroot.assert_any_call("/usr/local/sbin/x86-64-setup-patch-kio --initial")

    def test_envcan_patch_and_upgrade_hook_are_setup_assets(self) -> None:
        package_dir = Path(__file__).parent.parent / "package/kdeplasma-addons"
        patch_text = (package_dir / "envcan-weather-crash-guard.patch").read_text()
        hook_text = (
            package_dir / "90-x86-64-setup-kdeplasma-addons.hook"
        ).read_text()
        helper_text = (
            package_dir / "x86-64-setup-patch-kdeplasma-addons"
        ).read_text()
        pkgbuild = (package_dir / "PKGBUILD.in").read_text()

        self.assertIn("abortForecast", patch_text)
        self.assertIn("hourIndex", patch_text)
        self.assertIn("target_compile_options(envcan PRIVATE -fexceptions)", patch_text)
        self.assertIn("Target = kdeplasma-addons", hook_text)
        self.assertIn(
            "x86-64-setup-patch-kdeplasma-addons --hook",
            hook_text,
        )
        self.assertIn("plasma-plasmashell.service", helper_text)
        self.assertIn("corrosion", pkgbuild)
        self.assertIn("@KDE_DIRVER@", pkgbuild)
        self.assertIn("@SOURCE_SHA256@", pkgbuild)

    def test_envcan_patch_install_copies_assets_and_builds_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "kdeplasma-addons"
            source.mkdir()
            for name in (
                "PKGBUILD.in",
                "x86-64-setup-patch-kdeplasma-addons",
                "envcan-weather-crash-guard.patch",
                "90-x86-64-setup-kdeplasma-addons.hook",
            ):
                (source / name).write_text(name)
            build_root = root / "build"

            with (
                patch.object(h_install_packages, "_PATCHED_PACKAGE_ROOT", root),
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: build_root / path.lstrip("/"),
                ),
                patch.object(h_install_packages, "chroot") as chroot,
            ):
                h_install_packages._install_patched_package(
                    _patched_package("kdeplasma-addons"), "max"
                )

            self.assertEqual(
                (
                    build_root
                    / "usr/share/x86-64-setup/kdeplasma-addons/PKGBUILD.in"
                ).read_text(),
                "PKGBUILD.in",
            )
            self.assertEqual(
                (
                    build_root
                    / "etc/x86-64-setup/kdeplasma-addons.conf"
                ).read_text(),
                "BUILD_USER=max\n",
            )
            helper = (
                build_root
                / "usr/local/sbin/x86-64-setup-patch-kdeplasma-addons"
            )
            self.assertEqual(helper.read_text(), "x86-64-setup-patch-kdeplasma-addons")
            self.assertEqual(helper.stat().st_mode & 0o777, 0o755)
            chroot.assert_any_call(
                "pacman -S --needed --noconfirm "
                "corrosion extra-cmake-modules networkmanager-qt qt6-webengine"
            )
            chroot.assert_any_call(
                "/usr/local/sbin/x86-64-setup-patch-kdeplasma-addons --initial"
            )

    def test_kwin_patch_and_upgrade_hook_are_setup_assets(self) -> None:
        package_dir = Path(__file__).parent.parent / "package/kwin"
        patch_text = (package_dir / "kwin-tablet-startup-crash.patch").read_text()
        hook_text = (package_dir / "90-x86-64-setup-kwin.hook").read_text()
        helper_text = (package_dir / "x86-64-setup-patch-kwin").read_text()
        pkgbuild = (package_dir / "PKGBUILD.in").read_text()

        self.assertIn("+    if (!workspace()) {", patch_text)
        self.assertIn("+        if (!activeOutput) {", patch_text)
        self.assertIn("Target = kwin", hook_text)
        self.assertIn("x86-64-setup-patch-kwin --hook", hook_text)
        # Restarting the compositor from the hook would end the session.
        self.assertNotIn("systemctl", helper_text)
        self.assertIn("plasma-wayland-protocols", pkgbuild)
        self.assertIn("@KDE_DIRVER@", pkgbuild)
        self.assertIn("@SOURCE_SHA256@", pkgbuild)

    def test_proton_testing_fallback_supports_generic_pacman_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pacman_config = root / "etc/pacman.conf"
            pacman_config.parent.mkdir(parents=True)
            pacman_config.write_text(
                "[options]\n"
                "# CachyOS generic fallback\n"
                "[cachyos]\n"
            )

            with (
                patch.object(
                    h_install_packages,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(
                    h_install_packages,
                    "_protonvpn_version_is_supported",
                    return_value=False,
                ),
                patch.object(h_install_packages, "write_file") as write_file,
                patch.object(h_install_packages, "chroot"),
            ):
                h_install_packages._install_supported_protonvpn_stack()

            generated_config = write_file.call_args.args[1]
            self.assertIn("[extra-testing]", generated_config)
            self.assertLess(
                generated_config.index("[extra-testing]"),
                generated_config.index("# CachyOS generic fallback"),
            )


if __name__ == "__main__":
    unittest.main()

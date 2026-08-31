import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


h_install_packages = importlib.import_module("step.h_install_packages")


class PackageInstallTests(unittest.TestCase):
    def test_local_package_allowlist_has_checked_in_recipes(self) -> None:
        project_root = Path(__file__).parent.parent
        expected = {
            "dropbox": "dropbox",
            "libretro-gearsystem": "libretro-gearsystem",
            "ludusavi-bin": "ludusavi-bin",
            "proton-ge-custom-bin": "proton-ge-custom-bin",
            "proton-pass-bin": "proton-pass-bin",
            "wechat-bin": "wechat-bin",
            "cemu": "cemu",
            "libretro-azahar-git": "azahar-git",
            "rpcs3-bin": "rpcs3-bin",
            "shadps4-qtlauncher-pre-release-bin": "shadps4-qtlauncher-pre-release-bin",
            "forticlient-vpn": "forticlient-vpn",
            "applesmc-next-dkms": "applesmc-next-dkms",
            "mediatek-mt7927-dkms": "mediatek-mt7927-dkms",
        }

        self.assertEqual(h_install_packages._LOCAL_PACKAGE_SOURCES, expected)
        for source_name in expected.values():
            self.assertTrue((project_root / "package" / source_name / "PKGBUILD").is_file())

    def test_package_install_splits_repository_and_local_packages(self) -> None:
        repository, local = h_install_packages._split_extra_packages(
            ["sunshine", "dropbox", "vscodium", "cemu"]
        )

        self.assertEqual(repository, ["sunshine", "vscodium"])
        self.assertEqual(local, ["dropbox", "cemu"])

    def test_package_install_uses_pacman_for_repository_packages(self) -> None:
        with (
            patch.object(h_install_packages, "_mount_pip_cache"),
            patch.object(h_install_packages, "chroot") as chroot,
            patch.object(h_install_packages, "_install_local_packages") as local_install,
            patch.object(h_install_packages, "_install_supported_protonvpn_stack"),
            patch.object(h_install_packages, "_install_qca_openssl_compatibility_package"),
        ):
            h_install_packages.h_install_packages(["sunshine", "dropbox"], "max")

        chroot.assert_any_call("chown -R max:max /home/max")
        chroot.assert_any_call(
            "pacman -Q paru >/dev/null 2>&1 && pacman -R --noconfirm paru || true"
        )
        chroot.assert_any_call("pacman -S --noconfirm --needed sunshine")
        local_install.assert_called_once_with(["dropbox"], "max")

    def test_setup_contains_no_aur_or_helper_commands(self) -> None:
        project_root = Path(__file__).parent.parent
        setup_roots = (project_root / "config", project_root / "package", project_root / "step", project_root / "util")

        for root in setup_roots:
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix == ".pyc" or "__pycache__" in path.parts:
                    continue
                content = path.read_text(errors="replace").lower()
                self.assertNotIn("paru -S", content, path)
                self.assertNotIn("aur", content, path)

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

            target = build_root / "var/tmp/arch-setup-qca-qt6"
            self.assertEqual((target / "PKGBUILD").read_text(), "pkgname=qca-qt6\n")
            chroot.assert_any_call("chown -R max:max /var/tmp/arch-setup-qca-qt6")
            chroot.assert_any_call(
                "sh -c 'pacman -U --noconfirm "
                "/var/tmp/arch-setup-qca-qt6/qca-qt6-*.pkg.tar.zst'"
            )
            rmtree.assert_called_once_with(target, ignore_errors=True)
            chroot_user.assert_called_once_with(
                "cd /var/tmp/arch-setup-qca-qt6 && "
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

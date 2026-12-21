import importlib
import unittest

from config.loader import load_config
from util.boot_transaction import PREVIOUS_SORT_KEY, SORT_KEY
from util.testing import fake_build

signing = importlib.import_module("build.s_sign_boot_files")

ENTRY = (
    "title   Arch\n"
    "linux   /vmlinuz-linux-cachyos\n"
    "initrd  /amd-ucode.img\n"
    "initrd  /initramfs-linux-cachyos.img\n"
    "options cryptdevice=UUID=x:root root=/dev/mapper/root rootflags=subvol=@ rw\n"
    f"sort-key {SORT_KEY}\n"
)


class SignBootFilesTests(unittest.TestCase):
    def test_a_host_without_the_eac_kernel_is_left_alone(self) -> None:
        with fake_build() as build:
            signing.s_sign_boot_files("linux-cachyos", ["sbctl"])
            self.assertEqual(build.commands, [])
            self.assertEqual(list(build.root.iterdir()), [])

    def test_the_files_are_signed_and_the_entry_added_beside_the_normal_one(self) -> None:
        with fake_build() as build:
            entry = build.path("/boot/loader/entries/arch.conf")
            entry.parent.mkdir(parents=True)
            entry.write_text(ENTRY)
            signing.s_sign_boot_files("linux-cachyos", ["linux-cachyos-eac"])

            self.assertEqual(
                build.chroot_commands,
                ["/usr/local/libexec/x86-64-setup-sign-boot-files linux-cachyos"],
            )
            self.assertEqual(entry.read_text(), ENTRY)
            self.assertEqual(build.read("/boot/loader/entries/arch-eac.conf").splitlines(), [
                "title   Arch (Easy Anti-Cheat)",
                "linux   /vmlinuz-linux-cachyos-eac",
                "initrd  /amd-ucode.img",
                "initrd  /initramfs-linux-cachyos-eac.img",
                "options cryptdevice=UUID=x:root root=/dev/mapper/root rootflags=subvol=@ rw "
                + signing.EAC_OPTIONS,
                f"sort-key {signing.EAC_SORT_KEY}",
            ])

    def test_the_eac_entry_is_last_in_the_menu(self) -> None:
        self.assertLess(PREVIOUS_SORT_KEY, signing.EAC_SORT_KEY)

    def test_the_eac_kernel_is_never_the_normal_one_and_its_keys_are_kept(self) -> None:
        config = load_config("desktop")
        self.assertEqual(config.kernel, "linux-cachyos")
        self.assertIn(signing.EAC_KERNEL, config.packages.extra)
        self.assertIn("/var/lib/x86-64-setup-secure-boot", config.persisting_dirs)


if __name__ == "__main__":
    unittest.main()

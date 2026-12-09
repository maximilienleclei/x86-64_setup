import importlib
import io
import struct
import unittest
import zipfile
import zlib
from unittest.mock import patch

from util.testing import fake_build

cores = importlib.import_module("build.hd_retroarch_cores")
install_packages = importlib.import_module("build.h_install_packages")

_CACHE = "/home/max/.cache/paru/clone/x86-64-setup-libretro-cores"


def _archive(name: str, data: bytes) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(name, data)
    return stream.getvalue()


class _Buildbot:
    """The buildbot: its index and archives, as ``_fetch`` gets them."""

    def __init__(self, served: dict[str, bytes], index: dict[str, bytes] | None = None):
        self.served = served  # core -> what its archive holds
        self.index = served if index is None else index  # core -> what the index says it holds
        self.fetched: list[str] = []
        self.down = False

    def __call__(self, url: str) -> bytes:
        if self.down:
            raise OSError("unreachable")
        self.fetched.append(url.rsplit("/", 1)[1])
        if url.endswith("/.index-extended"):
            return "".join(
                f"2026-12-01 {zlib.crc32(data):08x} {core}_libretro.so.zip\n"
                for core, data in self.index.items()
            ).encode()
        core = url.rsplit("/", 1)[1].removesuffix("_libretro.so.zip")
        return _archive(f"{core}_libretro.so", self.served[core])


class RetroArchCoresTests(unittest.TestCase):
    def install(self, build, buildbot, names=("sameboy", "mgba")) -> None:
        with patch.object(cores, "_fetch", buildbot), patch.object(cores.time, "sleep"):
            cores.install_retroarch_cores(list(names), "max")

    def test_cores_are_downloaded_once_and_installed(self) -> None:
        buildbot = _Buildbot({"sameboy": b"sameboy 1.0.5", "mgba": b"mgba 0.11", "mame": b"mame"})
        with fake_build() as build:
            self.install(build, buildbot)
            self.assertEqual(build.path("/usr/lib/libretro/sameboy_libretro.so").read_bytes(), b"sameboy 1.0.5")
            self.assertEqual(build.path("/usr/lib/libretro/mgba_libretro.so").read_bytes(), b"mgba 0.11")
            # Only what the host asked for
            self.assertFalse(build.path("/usr/lib/libretro/mame_libretro.so").exists())
            self.assertIn(f"chown -R max:max {_CACHE}", build.chroot_commands)

            buildbot.fetched.clear()
            self.install(build, buildbot)
            self.assertEqual(buildbot.fetched, [".index-extended"])

    def test_a_new_build_replaces_the_cached_one(self) -> None:
        buildbot = _Buildbot({"sameboy": b"old"})
        with fake_build() as build:
            self.install(build, buildbot, ["sameboy"])
            buildbot.served = buildbot.index = {"sameboy": b"new"}
            self.install(build, buildbot, ["sameboy"])
            self.assertEqual(build.path("/usr/lib/libretro/sameboy_libretro.so").read_bytes(), b"new")

    def test_an_index_ahead_of_its_archive_does_not_download_it_every_time(self) -> None:
        # The index can list a newer build than the archive it serves.
        buildbot = _Buildbot({"ppsspp": b"served"}, index={"ppsspp": b"listed"})
        with fake_build() as build:
            self.install(build, buildbot, ["ppsspp"])
            self.assertEqual(build.path("/usr/lib/libretro/ppsspp_libretro.so").read_bytes(), b"served")
            buildbot.fetched.clear()
            self.install(build, buildbot, ["ppsspp"])
            self.assertEqual(buildbot.fetched, [".index-extended"])

    def test_a_broken_download_keeps_the_last_good_core(self) -> None:
        buildbot = _Buildbot({"sameboy": b"good"})
        with fake_build() as build:
            self.install(build, buildbot, ["sameboy"])
            buildbot.index = {"sameboy": b"newer"}
            with patch.object(cores, "_download", side_effect=zipfile.BadZipFile("truncated")):
                self.install(build, buildbot, ["sameboy"])
            self.assertEqual(build.path("/usr/lib/libretro/sameboy_libretro.so").read_bytes(), b"good")

    def test_the_last_good_cores_are_used_when_the_buildbot_is_down(self) -> None:
        buildbot = _Buildbot({"sameboy": b"sameboy", "mgba": b"mgba"})
        with fake_build() as build:
            self.install(build, buildbot)
            build.path("/usr/lib/libretro/sameboy_libretro.so").unlink()
            buildbot.down = True
            self.install(build, buildbot)
            self.assertEqual(build.path("/usr/lib/libretro/sameboy_libretro.so").read_bytes(), b"sameboy")

    def test_no_core_at_all_stops_the_build(self) -> None:
        buildbot = _Buildbot({})
        buildbot.down = True
        with fake_build() as build, self.assertRaisesRegex(RuntimeError, "No sameboy core"):
            self.install(build, buildbot, ["sameboy"])

    def test_a_core_asking_for_an_executable_stack_no_longer_does(self) -> None:
        # glibc refuses to load such a library (the buildbot's melonDS, 2026-12-01).
        def library(stack_flags: int) -> bytes:
            header = bytearray(64)
            header[:6] = b"\x7fELF\x02\x01"
            struct.pack_into("<Q", header, 0x20, 64)  # program headers right after
            struct.pack_into("<HH", header, 0x36, 56, 2)
            load = struct.pack("<II", 1, 5) + bytes(48)
            stack = struct.pack("<II", 0x6474E551, stack_flags) + bytes(48)
            return bytes(header) + load + stack

        buildbot = _Buildbot({"melonds": library(7), "sameboy": library(6)})
        with fake_build() as build:
            self.install(build, buildbot, ["melonds", "sameboy"])
            for core in ("melonds", "sameboy"):
                installed = build.path(f"/usr/lib/libretro/{core}_libretro.so").read_bytes()
                self.assertEqual(installed, library(6))
            # The cache keeps the buildbot's file as it is.
            self.assertEqual(build.path(f"{_CACHE}/melonds.so").read_bytes(), library(7))

    def test_cores_are_installed_after_the_packages(self) -> None:
        order = []
        with (
            fake_build(),
            patch.object(install_packages, "_repository_install", side_effect=lambda *a: order.append("packages")),
            patch.object(install_packages, "install_retroarch_cores",
                         side_effect=lambda names, user: order.append(("cores", names, user))),
            patch.object(install_packages, "install_proton_drive"),
            patch.object(install_packages, "_install_supported_protonvpn_stack"),
            patch.object(install_packages, "_install_qca_openssl_compatibility_package"),
            patch.object(install_packages, "_install_patched_packages"),
        ):
            install_packages.h_install_packages(["retroarch"], "max", ["sameboy"])
        self.assertEqual(order, ["packages", ("cores", ["sameboy"], "max")])


if __name__ == "__main__":
    unittest.main()

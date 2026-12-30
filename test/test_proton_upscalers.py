import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build import ne_setup_app_data as data
from config.hosts import HOSTS, UPSCALER_UPGRADES

SCRIPT = Path(__file__).resolve().parents[1] / "config/app/Proton/upscalers.py"
spec = importlib.util.spec_from_file_location("proton_upscalers", SCRIPT)
upscalers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upscalers)

GE = """    dlss_version: str = get_version(env, 'PROTON_DLSS_UPGRADE', 'default')
    fsr4_version: str = get_version(env, 'PROTON_FSR4_UPGRADE', 'default')
    ffx3_version: str = get_version(env, 'PROTON_FFX3_UPGRADE', '1.0.1.41314')
"""


def _file(section: str, version: str, content: bytes, dev: bool = False) -> dict:
    return {"version": version, "is_dev_file": dev, "zip_md5_hash": hashlib.md5(content).hexdigest().upper(),
            "download_url": f"https://example.org/{section}_v{version}.xz"}


class ProtonUpscalersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.files: dict[str, bytes] = {}
        self.manifest: dict[str, list] = {}
        for section in ("dlss", "dlss_d", "dlss_g", "fsr_40_drv", "optiscaler", "fsr_40_fg_dx12", "fsr_40_ldr_dx12",
                        "fsr_40_up_dx12", "fsr_31_vk", "fsr_31_dx12", "streamline", "xess"):
            entries = []
            for version, dev in (("1.0.1.41314", False), ("9.0", False), ("9.1", True)):
                content = f"{section} {version}".encode() * 200  # (A real one is more than 1 KiB)
                entry = _file(section, version, content, dev)
                self.files[entry["download_url"]] = content
                entries.append(entry)
            self.manifest[section] = entries
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "Proton"
        (self.home / "version/GE-Proton11-20-x86_64/protonfixes").mkdir(parents=True)
        (self.home / "version/GE-Proton11-20-x86_64/protonfixes/upscalers.py").write_text(GE)
        self.cache = self.home / upscalers.CACHE
        self.fetched: list[str] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run(self, result=None):
        with patch("sys.stdout"):  # (What it downloaded)
            return super().run(result)

    def _fetch(self, url: str) -> bytes:
        self.fetched.append(url)
        if url == upscalers.MANIFEST_URL:
            return json.dumps(self.manifest).encode()
        return self.files[url]

    def test_the_cache_gets_the_files_proton_takes_for_each_upgrade(self) -> None:
        self.assertTrue(upscalers.fill(self.home, "dlss", self._fetch))
        names = sorted(p.name for p in self.cache.iterdir())
        # The newest, not a development file; nothing of FSR, nor Streamline's (no neural rendering through it)
        self.assertEqual(names, ["dlss_d_v9.0.xz", "dlss_g_v9.0.xz", "dlss_v9.0.xz", "manifest.json"])
        self.assertEqual(json.loads((self.cache / "manifest.json").read_text()), self.manifest)
        self.assertTrue(upscalers.fill(self.home, "fsr4", self._fetch))
        names = sorted(p.name for p in self.cache.iterdir())
        self.assertEqual(names, ["fsr_31_dx12_v1.0.1.41314.xz", "fsr_31_vk_v1.0.1.41314.xz",  # (GE-Proton's own)
                                 "fsr_40_drv_v9.0.xz", "fsr_40_fg_dx12_v9.0.xz", "fsr_40_ldr_dx12_v9.0.xz",
                                 "fsr_40_up_dx12_v9.0.xz", "manifest.json", "optiscaler_v9.0.xz"])

    def test_a_file_already_there_is_not_downloaded_again(self) -> None:
        upscalers.fill(self.home, "dlss", self._fetch)
        self.fetched.clear()
        upscalers.fill(self.home, "dlss", self._fetch)
        self.assertEqual(self.fetched, [upscalers.MANIFEST_URL])

    def test_a_wrong_or_missing_file_leaves_the_cache_as_it_was(self) -> None:
        upscalers.fill(self.home, "dlss", self._fetch)
        before = {p.name: p.read_bytes() for p in self.cache.iterdir()}
        self.manifest["dlss"].insert(2, _file("dlss", "9.5", b"right" * 400))
        self.files[self.manifest["dlss"][2]["download_url"]] = b"wrong" * 400
        with patch("sys.stderr"):
            self.assertFalse(upscalers.fill(self.home, "dlss", self._fetch))
        self.assertEqual({p.name: p.read_bytes() for p in self.cache.iterdir()}, before)

        def offline(url: str) -> bytes:
            raise OSError("no network")

        with patch("sys.stderr"):
            self.assertFalse(upscalers.fill(self.home, "dlss", offline))
        self.assertEqual({p.name: p.read_bytes() for p in self.cache.iterdir()}, before)

    def test_build_runs_it_as_the_user_on_the_machines_that_get_an_upgrade(self) -> None:
        with patch.object(data, "copy_project_file") as copy, patch.object(data, "chroot_user") as chroot, \
                patch.object(data, "build_path", side_effect=lambda path: Path("/mnt/build") / path.lstrip("/")):
            data.setup_proton_upscalers("max", "dlss")
        script = "/usr/local/lib/x86-64-setup-proton/upscalers.py"
        copy.assert_called_once_with("config/app/Proton/upscalers.py", Path("/mnt/build" + script))
        chroot.assert_called_once_with(f"python3 -I {script} /home/max/app/Proton dlss", "max")
        self.assertEqual(UPSCALER_UPGRADES, {"legion": "dlss", "desktop": "fsr4"})
        self.assertTrue(set(UPSCALER_UPGRADES) <= set(HOSTS))
        self.assertTrue(set(UPSCALER_UPGRADES.values()) <= set(upscalers.UPGRADES))
        source = (SCRIPT.parents[3] / "build/n_setup_apps.py").read_text()
        self.assertIn("setup_proton_upscalers(username, UPSCALER_UPGRADES[hostname])", source)


if __name__ == "__main__":
    unittest.main()

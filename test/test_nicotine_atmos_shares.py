"""Nicotine+'s shares of the Dolby Atmos albums (config/app/Nicotine+/atmos_shares.py)."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

_SCRIPT = Path(__file__).resolve().parents[1] / "config/app/Nicotine+/atmos_shares.py"
_spec = importlib.util.spec_from_file_location("atmos_shares", _SCRIPT)
atmos = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atmos)

CONFIG = """[transfers]
downloaddir = /home/max/consume/listen/content
shared = {shared!r}
buddyshared = []

[server]
login = someone
"""


class AtmosSharesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.library = self.root / "listen#content"
        for rel, data in (("Gojira/Fortitude/01 - Born For One Thing.m4a", b"atmos"),
                          ("Gojira/Fortitude/cover.jpg", b"art"),
                          ("Slayyyter/WOR$T GIRL IN AMERICA/01 - a.m4a", b"atmos"),
                          ("Linkin Park/Meteora/01 - Foreword.flac", b"stereo"),
                          # Atmos and lossless in one folder: the FLAC comes first
                          ("Kid Cudi/Free/01. Free.flac", b"stereo"),
                          ("Kid Cudi/Free/01. Free.m4a", b"atmos"),
                          ("Kid Cudi/Free/02. Two.m4a", b"atmos"),
                          ("(2024) INSANO/01 x.m4a", b"atmos")):
            (self.library / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.library / rel).write_bytes(data)
        self.config = self.root / "config"
        self.probed = []
        def profile(track):
            self.probed.append(track.name)
            return "eac3 Dolby Digital Plus + Dolby Atmos" if track.read_bytes() == b"atmos" else "flac unknown"
        patch = mock.patch.object(atmos, "profile", profile)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, shared):
        self.config.write_text(CONFIG.format(shared=shared))

    def shared(self):
        line = next(l for l in self.config.read_text().splitlines() if l.startswith("shared = "))
        return eval(line.removeprefix("shared = "))  # noqa: S307 - the test's own file

    def test_each_atmos_album_is_shared_under_a_name_that_says_so(self):
        self.write([("listen#content", str(self.library))])
        self.assertTrue(atmos.update(self.config, self.root / "cache.json"))
        self.assertEqual(self.shared(), [
            ("listen#content", str(self.library)),
            ("(2024) INSANO [Dolby Atmos]", str(self.library / "(2024) INSANO")),
            ("Gojira - Fortitude [Dolby Atmos]", str(self.library / "Gojira/Fortitude")),
            ("Kid Cudi - Free [Dolby Atmos]", str(self.library / "Kid Cudi/Free")),
            ("Slayyyter - WOR$T GIRL IN AMERICA [Dolby Atmos]", str(self.library / "Slayyyter/WOR$T GIRL IN AMERICA")),
        ])
        text = self.config.read_text()
        self.assertIn("[server]\nlogin = someone\n", text)  # The rest of the file as it was
        # Again: nothing to change, and no track probed twice
        self.probed.clear()
        self.assertFalse(atmos.update(self.config, self.root / "cache.json"))
        self.assertEqual(self.probed, [])

    def test_an_album_gone_loses_its_share_and_the_user_s_shares_stay(self):
        self.write([("listen#content", str(self.library)), ("Mine", "/elsewhere"),
                    ("Old - Album [Dolby Atmos]", "/gone/Old/Album")])
        atmos.update(self.config, self.root / "cache.json")
        names = [s[0] for s in self.shared()]
        self.assertEqual(names[:2], ["listen#content", "Mine"])
        self.assertNotIn("Old - Album [Dolby Atmos]", names)
        self.assertEqual(len(names), 6)

    def test_two_albums_of_the_same_name_get_names_of_their_own(self):
        other = self.root / "other"
        (other / "Gojira/Fortitude").mkdir(parents=True)
        (other / "Gojira/Fortitude/01.m4a").write_bytes(b"atmos")
        self.write([("listen#content", str(self.library)), ("other", str(other))])
        atmos.update(self.config, self.root / "cache.json")
        names = [s[0] for s in self.shared()]
        self.assertIn("Gojira - Fortitude [Dolby Atmos]", names)
        self.assertIn("Gojira - Fortitude 2 [Dolby Atmos]", names)

    def test_nothing_shared_yet_and_nicotine_running_change_nothing(self):
        self.config.write_text("[transfers]\ndownloaddir = /x\n")
        self.assertFalse(atmos.update(self.config, self.root / "cache.json"))
        self.write([("listen#content", str(self.library))])
        before = self.config.read_text()
        with mock.patch.object(atmos, "nicotine_running", return_value=True):
            atmos.main(["atmos_shares.py", str(self.config)])
        self.assertEqual(self.config.read_text(), before)

    def test_nicotine_running_is_told_by_its_command_line(self):
        proc = self.root / "proc"
        (proc / "12").mkdir(parents=True)
        (proc / "12/cmdline").write_bytes(b"/usr/bin/python\0/usr/bin/nicotine\0--hidden\0")
        self.assertTrue(atmos.nicotine_running(proc))
        (proc / "12/cmdline").write_bytes(b"bash\0-c\0pkill -f /usr/bin/nicotine\0")
        self.assertFalse(atmos.nicotine_running(proc))


class InstallTests(unittest.TestCase):
    def test_the_launcher_runs_it_before_nicotine_starts(self):
        wrappers = importlib.import_module("build.na_setup_app_wrappers")
        with fake_build() as build:
            wrappers.install_app_wrappers()
            script = build.read("/usr/local/lib/x86-64-setup/nicotine/atmos_shares.py")
            launcher = build.read("/usr/local/bin/nicotine")
        self.assertIn("[Dolby Atmos]", script)
        self.assertLess(launcher.index("nicotine/atmos_shares.py"), launcher.index("exec "))


if __name__ == "__main__":
    unittest.main()

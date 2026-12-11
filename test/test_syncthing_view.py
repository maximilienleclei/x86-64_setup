"""config/app/Syncthing/colon_view.py: a folder as Android can store it, for Syncthing."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "config/app/Syncthing/colon_view.py"
_spec = importlib.util.spec_from_file_location("colon_view", _SCRIPT)
view = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(view)

# The interpreter that has pyfuse3 (the desktop's python-pyfuse3; PYFUSE3_PYTHON elsewhere)
_PYTHON = os.environ.get("PYFUSE3_PYTHON", sys.executable)


def _can_mount() -> bool:
    if not os.path.exists("/dev/fuse") or not shutil.which("fusermount3"):
        return False
    return subprocess.run([_PYTHON, "-c", "import pyfuse3, trio"], capture_output=True).returncode == 0


class NamesTests(unittest.TestCase):
    def test_what_android_refuses_shows_as_its_look_alike_and_back(self) -> None:
        self.assertEqual(view.to_view("Zelda II: The Adventure of Link.nes"), "Zelda II∶ The Adventure of Link.nes")
        self.assertEqual(view.to_real("Zelda II∶ The Adventure of Link.srm"), "Zelda II: The Adventure of Link.srm")
        for name in ('a:b*c?d"e<f>g|h\\i', "Plain name.iso", "Pokémon ²"):
            self.assertEqual(view.to_real(view.to_view(name)), name)
            self.assertFalse(set(view.to_view(name)) & set(view.VIEW_OF))

    def test_a_real_name_with_a_look_alike_is_not_shown(self) -> None:
        self.assertEqual(view.view_names(["a:b", "a∶b", "c"]), [("a∶b", "a:b"), ("c", "c")])

    def test_a_disc_index_lists_its_files_as_the_view_names_them(self) -> None:
        cue = ('\ufeffFILE "02 Akumajō Dracula X: Chi no Rondo.iso" BINARY\r\n'
               '  TRACK 02 MODE1/2048\r\n    INDEX 01 00:02:00\r\n').encode()
        self.assertEqual(view.index_to_view("Akumajō Dracula X: Chi no Rondo.cue", cue).decode(),
                         '\ufeffFILE "02 Akumajō Dracula X∶ Chi no Rondo.iso" BINARY\r\n'
                         '  TRACK 02 MODE1/2048\r\n    INDEX 01 00:02:00\r\n')  # The time keeps its colons
        m3u = b"#EXTM3U\nPersona: Disc 1.cue\nPersona: Disc 2.cue\n"
        self.assertEqual(view.index_to_view("Persona.m3u", m3u), "#EXTM3U\nPersona∶ Disc 1.cue\nPersona∶ Disc 2.cue\n".encode())
        gdi = b"3\n1 0 4 2352 a:1.bin 0\n2 600 0 2352 \"b: 2.raw\" 0\n"
        self.assertEqual(view.index_to_view("x.gdi", gdi), "3\n1 0 4 2352 a∶1.bin 0\n2 600 0 2352 \"b∶ 2.raw\" 0\n".encode())
        self.assertTrue(view.is_index("R4: Ridge Racer Type 4.CUE"))
        self.assertFalse(view.is_index("R4: Ridge Racer Type 4.bin"))


@unittest.skipUnless(_can_mount(), "needs FUSE and pyfuse3")
class MountTests(unittest.TestCase):
    """A real mount, used as Syncthing and RetroArch on Android use it."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        base = Path(self._temporary.name)
        self.real, self.view = base / "real", base / "view"
        (self.real / "saves/melonDS").mkdir(parents=True)
        (self.real / "saves/melonDS/Phoenix Wright: Ace Attorney.sav").write_bytes(b"case 1")
        (self.real / "old∶name.sav").write_bytes(b"from before")
        self.view.mkdir()
        self.process = subprocess.Popen([_PYTHON, str(_SCRIPT), str(self.real), str(self.view)],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 15
        while not os.path.ismount(self.view):
            if time.monotonic() > deadline or self.process.poll() is not None:
                self.fail(f"Not mounted: {self.process.communicate(timeout=5)[0].decode()}")
            time.sleep(0.05)

    def tearDown(self) -> None:
        subprocess.run(["fusermount3", "-u", str(self.view)], capture_output=True)
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.process.stdout.close()
        self._temporary.cleanup()

    def test_android_sees_look_alikes_and_what_it_writes_gets_the_real_names(self) -> None:
        shown = self.view / "saves/melonDS/Phoenix Wright∶ Ace Attorney.sav"
        self.assertEqual(os.listdir(self.view / "saves/melonDS"), ["Phoenix Wright∶ Ace Attorney.sav"])
        self.assertEqual(shown.read_bytes(), b"case 1")
        self.assertNotIn("old∶name.sav", os.listdir(self.view))  # Would clash with a real "old:name.sav"

        # Syncthing writes a temporary file, sets its time, then renames it over the old one
        temporary = self.view / "saves/melonDS/.syncthing.Phoenix Wright∶ Ace Attorney.sav.tmp"
        temporary.write_bytes(b"case 2")
        os.utime(temporary, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
        os.chmod(temporary, 0o640)
        os.rename(temporary, shown)
        real = self.real / "saves/melonDS/Phoenix Wright: Ace Attorney.sav"
        self.assertEqual(real.read_bytes(), b"case 2")
        self.assertEqual(real.stat().st_mtime_ns, 1_700_000_000_000_000_000)
        self.assertEqual(real.stat().st_mode & 0o777, 0o640)
        self.assertEqual(sorted(os.listdir(self.real / "saves/melonDS")), ["Phoenix Wright: Ace Attorney.sav"])

        # A new folder and file from a phone, in place, appended to, truncated; then deleted
        (self.view / "states/Genesis Plus GX").mkdir(parents=True)
        state = self.view / "states/Genesis Plus GX/Shinobi III∶ Return of the Ninja Master.state1"
        with open(state, "wb") as f:
            f.write(b"x" * 10)
        with open(state, "ab") as f:
            f.write(b"y")
        os.truncate(state, 5)
        self.assertEqual((self.real / "states/Genesis Plus GX/Shinobi III: Return of the Ninja Master.state1")
                         .read_bytes(), b"xxxxx")
        state.unlink()
        shutil.rmtree(self.view / "states")
        self.assertFalse((self.real / "states").exists())
        self.assertGreater(os.statvfs(self.view).f_blocks, 0)

    def test_a_disc_index_reads_with_the_names_its_files_show_with(self) -> None:
        game = self.real / "R4: Ridge Racer Type 4"
        game.mkdir()
        (game / "R4: Ridge Racer Type 4.bin").write_bytes(b"data")
        (game / "R4: Ridge Racer Type 4.cue").write_bytes(b'FILE "R4: Ridge Racer Type 4.bin" BINARY\n')
        shown = self.view / "R4∶ Ridge Racer Type 4/R4∶ Ridge Racer Type 4.cue"
        expected = 'FILE "R4∶ Ridge Racer Type 4.bin" BINARY\n'.encode()
        self.assertEqual(shown.read_bytes(), expected)
        self.assertEqual(shown.stat().st_size, len(expected))  # Syncthing sees the size it reads
        self.assertTrue((self.view / "R4∶ Ridge Racer Type 4/R4∶ Ridge Racer Type 4.bin").exists())
        self.assertEqual((game / "R4: Ridge Racer Type 4.cue").read_bytes(), b'FILE "R4: Ridge Racer Type 4.bin" BINARY\n')

    def test_a_renamed_folder_keeps_what_it_holds_reachable(self) -> None:
        os.rename(self.view / "saves", self.view / "saves∶2")
        self.assertEqual((self.view / "saves∶2/melonDS/Phoenix Wright∶ Ace Attorney.sav").read_bytes(), b"case 1")
        self.assertTrue((self.real / "saves:2/melonDS/Phoenix Wright: Ace Attorney.sav").is_file())


if __name__ == "__main__":
    unittest.main()

"""config/setup/machine_state/machine_state.py: a machine's state kept in private/secrets/, put back after a reinstall."""

import importlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from util.testing import fake_build

_ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location("machine_state", _ROOT / "config/setup/machine_state/machine_state.py")
machine_state = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(machine_state)
j_configure_system = importlib.import_module("build.j_configure_system")


class MachineStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = tempfile.TemporaryDirectory()
        root = Path(self.work.name)
        self.secrets = root / "checkout/private/secrets"
        self.marks = root / "marks"
        self.key = root / "home/.ssh/id_ed25519"
        self.node = root / "var/lib/tailscale/tailscaled.state"
        for path in (self.key, self.node):
            path.parent.mkdir(parents=True)

    def tearDown(self) -> None:
        self.work.cleanup()

    def state(self, *items: Path) -> "machine_state.State":
        return machine_state.State("desktop", self.secrets, [str(i) for i in items or (self.key, self.node)], self.marks)

    def stored(self, path: Path) -> Path:
        return self.secrets / "state/desktop" / str(path).strip("/")

    def test_a_machine_keeps_its_own_and_saves_what_changes(self) -> None:
        self.secrets.mkdir(parents=True)
        self.key.write_text("key one")
        self.state().restore()  # Nothing kept yet: this machine's are its own
        self.state().save()
        self.assertEqual(self.stored(self.key).read_text(), "key one")
        self.assertFalse(self.stored(self.node).exists())  # Not there: nothing to keep

        self.key.write_text("key two")
        self.node.write_text("node")
        self.state().save()
        self.assertEqual(self.stored(self.key).read_text(), "key two")
        self.assertEqual(self.stored(self.node).read_text(), "node")
        meta = json.loads((self.secrets / "state/desktop/meta.json").read_text())
        self.assertIn(str(self.key), meta)

    def test_a_reinstall_gets_its_state_back_at_the_next_boot(self) -> None:
        self.secrets.mkdir(parents=True)
        self.key.write_text("the machine's key")
        self.key.chmod(0o600)
        self.node.write_text("the machine's node")
        self.state().save()

        # A reinstall: no marks, new files made before Proton Drive brought private/secrets/
        for mark in self.marks.iterdir():
            mark.unlink()
        self.key.write_text("a new key")
        self.key.chmod(0o644)
        self.node.write_text("a new node")
        self.state().save()  # The good copies in private/secrets/ are never replaced by these
        self.assertEqual(self.stored(self.key).read_text(), "the machine's key")

        self.state().restore()  # The next boot
        self.assertEqual(self.key.read_text(), "the machine's key")
        self.assertEqual(self.node.read_text(), "the machine's node")
        self.assertEqual(Path(str(self.key) + ".before-restore").read_text(), "a new key")
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)

        self.key.write_text("changed after")
        self.state().restore()  # Restored once: a later boot leaves it alone
        self.assertEqual(self.key.read_text(), "changed after")

    def test_nothing_happens_before_secrets_is_here(self) -> None:
        self.key.write_text("a new key")
        self.state().restore()
        self.state().save()
        self.assertFalse(self.marks.exists())
        self.assertFalse(self.secrets.exists())

    def test_a_database_is_kept_consistent_and_its_journal_set_aside(self) -> None:
        self.secrets.mkdir(parents=True)
        db = Path(self.work.name) / "var/lib/private/headscale/db.sqlite"
        db.parent.mkdir(parents=True)
        connection = sqlite3.connect(db)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE nodes (name TEXT)")
        connection.execute("INSERT INTO nodes VALUES ('legion')")
        connection.commit()
        self.state(db).save()  # While open, its last rows only in the WAL
        connection.close()
        copy = sqlite3.connect(self.stored(db))
        self.assertEqual(copy.execute("SELECT name FROM nodes").fetchall(), [("legion",)])
        copy.close()

        for mark in self.marks.iterdir():
            mark.unlink()
        db.unlink()
        Path(str(db) + "-wal").write_text("a fresh database's journal")
        self.state(db).restore()
        self.assertFalse(Path(str(db) + "-wal").exists())
        restored = sqlite3.connect(db)
        self.assertEqual(restored.execute("SELECT name FROM nodes").fetchall(), [("legion",)])
        restored.close()

    def test_the_build_lists_the_hosts_files_and_starts_both_units(self) -> None:
        with fake_build() as build:
            j_configure_system._install_machine_state(
                "desktop", "max", ["~/.ssh/id_ed25519", "/var/lib/tailscale/tailscaled.state"]
            )
            listing = json.loads(build.read("/etc/x86-64-setup/machine-state"))
            self.assertEqual(listing["host"], "desktop")
            self.assertEqual(listing["items"], ["/home/max/.ssh/id_ed25519", "/var/lib/tailscale/tailscaled.state"])
            self.assertTrue(listing["secrets"].endswith("x86-64_setup/private/secrets"))
            restore = build.read("/etc/systemd/system/x86-64-setup-machine-state-restore.service")
            for before in ("tailscaled.service", "x86-64-setup-headscale.service", "display-manager.service"):
                self.assertIn(before, restore)
            self.assertIn(
                "systemctl enable x86-64-setup-machine-state-restore.service x86-64-setup-machine-state-save.path",
                build.chroot_commands,
            )
            # Saved when one of them changes, never on a schedule
            self.assertFalse(build.path("/etc/systemd/system/x86-64-setup-machine-state-save.timer").exists())
            watched = build.read("/etc/systemd/system/x86-64-setup-machine-state-save.path.d/items.conf")
            self.assertEqual(watched, "[Path]\nPathChanged=/home/max/.ssh/id_ed25519\n"
                                      "PathChanged=/var/lib/tailscale/tailscaled.state\n")
            save = build.read("/etc/systemd/system/x86-64-setup-machine-state-save.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-machine-state save --after 300\n", save)

    def test_a_stop_ends_the_wait_and_the_save_goes_on(self) -> None:
        import signal
        import threading
        import time
        previous = signal.getsignal(signal.SIGTERM)
        try:
            threading.Timer(0.1, os.kill, (os.getpid(), signal.SIGTERM)).start()
            started = time.monotonic()
            machine_state.settle(30)
            self.assertLess(time.monotonic() - started, 5)
        finally:
            signal.signal(signal.SIGTERM, previous)


class LegtopLinkTests(unittest.TestCase):
    def test_the_cable_is_a_connection_on_the_hosts_with_one(self) -> None:
        with fake_build() as build:
            old = build.path("/etc/NetworkManager/system-connections/llm-direct.nmconnection")
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_text("[connection]\nid=llm-direct\n")
            j_configure_system._install_legtop_link("desktop", {"interface": "enp16s0", "address": "10.42.0.1/24"})
            self.assertFalse(old.exists())  # Its former name: two files of one UUID otherwise
            path = "/etc/NetworkManager/system-connections/legtop.nmconnection"
            text = build.read(path)
            self.assertIn("interface-name=enp16s0", text)
            self.assertIn("address1=10.42.0.1/24", text)
            self.assertIn("never-default=true", text)
            self.assertEqual(build.path(path).stat().st_mode & 0o777, 0o600)  # NetworkManager reads no other

        with fake_build() as build:
            j_configure_system._install_legtop_link("deck", None)
            self.assertFalse(build.path("/etc/NetworkManager/system-connections/legtop.nmconnection").exists())


if __name__ == "__main__":
    unittest.main()


class MarksPersistTests(unittest.TestCase):
    def test_the_restore_marks_are_kept_across_boots(self) -> None:
        # Without them every boot restores each item again, over the live file
        from config.loader import load_config
        from config.hosts import HOSTS
        from util.testing import fake_build
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            self.assertIn(str(machine_state.MARKS), config.persisting_dirs, host)


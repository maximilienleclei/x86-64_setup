import hashlib
import hmac
import importlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from util.shell import PROJECT_ROOT
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")


def _load_hub():
    spec = importlib.util.spec_from_file_location(
        "clipboard_sync_hub", PROJECT_ROOT / "config/app/Clipboard Sync/clipboard_sync_hub.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hub_module = _load_hub()


class InstallTests(unittest.TestCase):
    def test_installs_hub_unit_and_key(self) -> None:
        with (
            patch.object(services, "CLIPBOARD_PUSH_KEY") as key,
            tempfile.TemporaryDirectory() as secrets,
            fake_build() as build,
        ):
            key.is_file.return_value = True
            key.read_text.return_value = "00" * 32
            (Path(secrets) / "clipboard_sync_tls.crt").write_text("CERT")
            (Path(secrets) / "clipboard_sync_tls.key").write_text("KEY")
            (Path(secrets) / "clipboard_sync_ca.crt").write_text("CA")
            with (
                patch.object(services, "CLIPBOARD_SYNC_TLS", Path(secrets) / "clipboard_sync_tls"),
                patch.object(services, "CLIPBOARD_SYNC_CA", Path(secrets) / "clipboard_sync_ca"),
            ):
                services.setup_clipboard_sync("max")
            root = build.root
            script = root / "usr/local/bin/x86-64-setup-clipboard-sync"
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            unit = "x86-64-setup-clipboard-sync.service"
            self.assertIn(
                "ExecStart=/usr/local/bin/x86-64-setup-clipboard-sync",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            # wl-copy cannot make its directory in the read-only /tmp
            self.assertIn(
                "Environment=TMPDIR=%C/x86-64-setup-clipboard-sync",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            self.assertTrue(
                (root / "etc/systemd/user/graphical-session.target.wants" / unit).is_symlink()
            )
            installed = root / "etc/x86-64-setup/clipboard_push.key"
            self.assertEqual(installed.read_text(), "00" * 32)
            self.assertEqual(installed.stat().st_mode & 0o777, 0o640)
            self.assertIn(
                "chown root:max /etc/x86-64-setup/clipboard_push.key", build.chroot_commands
            )
            self.assertEqual((root / "etc/x86-64-setup/clipboard_sync_ca.crt").read_text(), "CA")
            # Who may connect is the hub's own list, not a root timer's
            self.assertFalse((root / "usr/local/bin/x86-64-setup-clipboard-sync-nodes").exists())
            tls_key = root / "etc/x86-64-setup/clipboard_sync_tls.key"
            self.assertEqual(tls_key.read_text(), "KEY")
            self.assertEqual(tls_key.stat().st_mode & 0o777, 0o640)
            self.assertIn(
                "chown root:max /etc/x86-64-setup/clipboard_sync_tls.key", build.chroot_commands
            )


class ClientInstallTests(unittest.TestCase):
    def test_installs_client_unit_and_this_computers_certificate(self) -> None:
        with tempfile.TemporaryDirectory() as secrets, fake_build() as build:
            secrets = Path(secrets)
            (secrets / "devices").mkdir()
            for name, text in (("key", "00" * 32), ("tls.crt", "HUB"), ("devices/legion.crt", "CRT"), ("devices/legion.key", "KEY")):
                (secrets / name).write_text(text)
            with (
                patch.object(services, "CLIPBOARD_PUSH_KEY", secrets / "key"),
                patch.object(services, "CLIPBOARD_SYNC_TLS", secrets / "tls"),
                patch.object(services, "CLIPBOARD_SYNC_DEVICES", secrets / "devices"),
            ):
                services.setup_clipboard_sync_client("max", "legion")
            root = build.root
            unit = "x86-64-setup-clipboard-sync-client.service"
            self.assertIn(
                "ExecStart=/usr/local/bin/x86-64-setup-clipboard-sync client",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            # wl-copy cannot make its directory in the read-only /tmp
            self.assertIn(
                "Environment=TMPDIR=%C/x86-64-setup-clipboard-sync",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            self.assertTrue((root / "etc/systemd/user/graphical-session.target.wants" / unit).is_symlink())
            device_key = root / "etc/x86-64-setup/clipboard_sync_device.key"
            self.assertEqual(device_key.read_text(), "KEY")
            self.assertEqual(device_key.stat().st_mode & 0o777, 0o640)
            self.assertIn("chown root:max /etc/x86-64-setup/clipboard_sync_device.key", build.chroot_commands)


class HubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.hub = hub_module.Hub(Path(self.directory.name), desktop=False)
        # No 10-minute timers left running after the tests.
        timer = patch.object(hub_module.threading, "Timer")
        timer.start()
        self.addCleanup(timer.stop)
        self.addCleanup(self.directory.cleanup)

    def test_the_token_is_the_apps(self) -> None:
        key = b"k" * 32
        # Clipboard Sync: Hub.hmac(key, "trigger", empty body).
        expected = hmac.new(key, b"trigger\n", hashlib.sha256).hexdigest()
        self.assertEqual(hub_module.token(key), expected)

    def test_a_clip_goes_to_the_others_not_back_to_its_origin(self) -> None:
        clip = self.hub.publish_text("phone-26", "hello")
        self.assertIsNone(self.hub.wait("phone-26", 0, 0))
        answer = self.hub.wait("phone-10", 0, 0)
        self.assertEqual(answer["id"], clip.id)
        self.assertEqual(answer["kind"], "text")
        self.assertIsNone(self.hub.wait("phone-10", clip.id, 0))

    def test_a_watcher_is_on_until_it_falls_silent(self) -> None:
        # A whole number: (start + WATCHER_S) - start must come back exactly
        # WATCHER_S, which it does not for every value time.monotonic() gives.
        start = self.hub.started = 1000.0
        # Not heard from yet: on while it may still say so.
        self.assertTrue(self.hub.watcher_on("phone-0", start + hub_module.WATCHER_EVERY_S))
        self.assertFalse(self.hub.watcher_on("phone-0", start + hub_module.WATCHER_S))
        self.hub.watcher_runs("phone-0", start + 1000)
        self.assertTrue(self.hub.watcher_on("phone-0", start + 1000 + hub_module.WATCHER_EVERY_S))
        self.assertFalse(self.hub.watcher_on("phone-0", start + 1000 + hub_module.WATCHER_S))
        # Another device's watcher says nothing about this one.
        self.hub.watcher_runs("s10", start + 5000)
        self.assertFalse(self.hub.watcher_on("phone-0", start + 5000))

    def test_a_copy_notice_asks_that_profile_to_read(self) -> None:
        self.hub.copied("phone-0", 26)
        self.assertIsNone(self.hub.wait("phone-10", 0, 0))
        self.assertEqual(self.hub.wait("phone-26", 0, 0), {"read": True})

    def test_a_single_profile_device_notices_its_own_copies(self) -> None:
        self.hub.copied("s10", 0)
        self.assertEqual(self.hub.wait("s10", 0, 0), {"read": True})

    def test_one_copy_logged_twice_is_read_once(self) -> None:
        self.hub.copied("phone-0", 26)
        self.assertEqual(self.hub.wait("phone-26", 0, 0), {"read": True})
        self.hub.copied("phone-0", 26)
        self.assertIsNone(self.hub.wait("phone-26", 0, 0))

    def test_writing_a_received_clip_is_not_read_back(self) -> None:
        clip = self.hub.publish_text("desktop", "hello")
        self.assertEqual(self.hub.wait("phone-26", 0, 0)["id"], clip.id)
        self.hub.copied("phone-0", 26)  # its own write, while downloading
        self.assertIsNone(self.hub.wait("phone-26", clip.id, 0))
        self.hub.copied("phone-0", 26)  # its own write, just after
        self.assertIsNone(self.hub.wait("phone-26", clip.id, 0))

    def test_writing_a_received_clip_is_not_read_back_over_a_slow_network(self) -> None:
        # The tablet on Proton VPN: its write's two log lines reached the hub
        # 2.2 s and 4.3 s after it came back waiting; the read that followed
        # put Brave's full-screen video in picture-in-picture.
        clip = self.hub.publish_text("desktop", "hello")
        self.assertEqual(self.hub.wait("tablet", 0, 0)["id"], clip.id)
        self.assertIsNone(self.hub.wait("tablet", clip.id, 0))  # back waiting
        back = hub_module.time.monotonic()
        for late in (2.2, 4.3):
            self.hub.copied("tablet", 0, now=back + late)
            self.assertIsNone(self.hub.wait("tablet", clip.id, 0))

    def test_a_copy_well_after_a_received_clip_is_read(self) -> None:
        clip = self.hub.publish_text("desktop", "hello")
        self.assertEqual(self.hub.wait("tablet", 0, 0)["id"], clip.id)
        self.assertIsNone(self.hub.wait("tablet", clip.id, 0))
        self.hub.copied("tablet", 0, now=hub_module.time.monotonic() + hub_module.ECHO_S + 1)
        self.assertEqual(self.hub.wait("tablet", clip.id, 0), {"read": True})

    def test_clearing_replaces_the_clip_with_a_space(self) -> None:
        clip = self.hub.publish_text("phone-26", "secret")
        self.hub.clear(clip.id)
        answer = self.hub.wait("phone-26", clip.id, 0)
        self.assertEqual(answer["origin"], "clear")
        self.assertEqual(self.hub.item(answer["id"], 0).path.read_text(), " ")

    def test_a_newer_clip_is_not_cleared_by_an_older_timer(self) -> None:
        old = self.hub.publish_text("phone-26", "old")
        new = self.hub.publish_text("phone-26", "new")
        self.hub.clear(old.id)
        self.assertEqual(self.hub.current.id, new.id)

    def test_only_the_newest_clips_are_kept(self) -> None:
        clips = [self.hub.publish_text("desktop", str(n)) for n in range(5)]
        self.assertIsNone(self.hub.item(clips[0].id, 0))
        self.assertFalse((Path(self.directory.name) / str(clips[0].id)).exists())
        self.assertIsNotNone(self.hub.item(clips[-1].id, 0))

    def test_a_clear_leaves_nothing_older(self) -> None:
        older = self.hub.publish_text("phone-26", "older")
        clip = self.hub.publish_text("phone-26", "secret")
        self.hub.clear(clip.id)
        for gone in (older, clip):
            self.assertIsNone(self.hub.item(gone.id, 0))
            self.assertFalse((Path(self.directory.name) / str(gone.id)).exists())
        self.assertEqual(list(self.hub.clips), [self.hub.current.id])


class AccessTests(unittest.TestCase):
    def test_only_listed_devices(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            devices = Path(directory) / "devices"
            self.assertEqual(hub_module.current_devices(devices), set())  # fail closed
            devices.write_text("# lost: s10\nphone-26\n\ns9 \n")
            self.assertEqual(hub_module.current_devices(devices), {"phone-26", "s9"})

    def test_the_certificate_names_the_device(self) -> None:
        certificate = {"subject": ((("commonName", "s9"),),)}
        self.assertEqual(hub_module.certificate_name(certificate), "s9")
        self.assertIsNone(hub_module.certificate_name(None))


class KeyExchangeTests(unittest.TestCase):
    def test_the_group_of_a_real_handshake(self) -> None:
        import socket
        import ssl
        import subprocess
        import threading

        with tempfile.TemporaryDirectory() as directory:
            key, cert = Path(directory) / "key", Path(directory) / "cert"
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=t",
                 "-keyout", key, "-out", cert, "-days", "1"],
                check=True, capture_output=True,
            )
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.minimum_version = ssl.TLSVersion.TLSv1_3
            server.load_cert_chain(cert, key)
            server._msg_callback = hub_module.record_group
            listener = socket.create_server(("127.0.0.1", 0))
            groups = []

            def serve() -> None:
                connection, _ = listener.accept()
                with server.wrap_socket(connection, server_side=True) as tls:
                    groups.append(getattr(tls, "key_exchange", None))

            thread = threading.Thread(target=serve)
            thread.start()
            client = ssl.create_default_context(cafile=cert)
            client.check_hostname = False
            with client.wrap_socket(socket.create_connection(listener.getsockname())):
                pass
            thread.join()
            listener.close()
        # OpenSSL 3.5 and later prefer the post-quantum hybrid.
        self.assertEqual(groups, ["X25519MLKEM768"])

    def test_a_server_hello_without_key_share(self) -> None:
        self.assertIsNone(hub_module.server_hello_group(b"\x02\x00\x00\x10" + bytes(6)))


class FileListTests(unittest.TestCase):
    def test_the_same_files_however_written(self) -> None:
        a = hub_module.file_list("file:///home/max/a%20b.txt\r\n")
        b = hub_module.file_list("# copied\nfile:///home/max/a b.txt\n")
        self.assertEqual(a, b)


class PngTests(unittest.TestCase):
    def test_a_png_is_used_as_it_is(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0"
            path.write_bytes(b"\x89PNG\r\n\x1a\n rest")
            self.assertEqual(hub_module.as_png(path), path)


class NameTests(unittest.TestCase):
    def test_a_device_cannot_pick_the_path(self) -> None:
        self.assertEqual(hub_module.safe_name("../../.bashrc"), "bashrc")
        self.assertEqual(hub_module.safe_name("report final.pdf"), "report final.pdf")
        self.assertEqual(hub_module.safe_name(""), "file")


class ClassifyTests(unittest.TestCase):
    def test_kinds(self) -> None:
        classify = hub_module.classify
        self.assertEqual(classify(["text/uri-list"], "file:///home/a.pdf\r\n"), "files")
        # A browser's copied link is not a file.
        self.assertEqual(
            classify(["text/uri-list", "text/plain"], "https://example.org\r\n"), "text"
        )
        self.assertEqual(classify(["text/html", "text/plain;charset=utf-8"], None), "html")
        self.assertEqual(classify(["image/png", "text/html"], None), "image")
        self.assertIsNone(classify(["application/x-kde-onlyReplaceEmpty"], None))


if __name__ == "__main__":
    unittest.main()

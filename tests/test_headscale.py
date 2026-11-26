import hashlib
import importlib
import unittest
from unittest.mock import patch

from config.loader import load_config
from util.testing import fake_build

services = importlib.import_module("step.nb_setup_app_services")


class HeadscaleTests(unittest.TestCase):
    def test_installs_pinned_binary_config_and_units(self) -> None:
        binary = b"headscale binary"
        with (
            patch.object(services, "_download_headscale", return_value=binary),
            patch.object(services, "PORKBUN_KEY") as key,
            fake_build() as build,
        ):
            key.is_file.return_value = True
            key.read_text.return_value = '{"apikey": "pk1_x", "secretapikey": "sk1_y"}'
            services.setup_headscale()
            root = build.root
            self.assertEqual((root / "usr/local/bin/headscale").read_bytes(), binary)
            config = (root / "etc/headscale/config.yaml").read_text()
            self.assertIn("server_url: https://headscale.maximilien.leclei.net", config)
            self.assertIn("listen_addr: 0.0.0.0:8443", config)
            self.assertIn("tls_letsencrypt_challenge_type: TLS-ALPN-01", config)
            for link in (
                "multi-user.target.wants/x86-64-setup-headscale.service",
                "timers.target.wants/x86-64-setup-headscale-ddns.timer",
            ):
                self.assertTrue((root / "etc/systemd/system" / link).is_symlink(), link)
            secret = root / "etc/x86-64-setup/porkbun_api.json"
            self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
            hook = root / "etc/NetworkManager/dispatcher.d/90-headscale-return-route"
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)

    def test_download_refuses_a_wrong_checksum(self) -> None:
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"tampered"

        with patch.object(services.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaises(RuntimeError):
                services._download_headscale()
        self.assertNotEqual(
            hashlib.sha256(b"tampered").hexdigest(), services.HEADSCALE_SHA256
        )

    def test_state_is_persisted_on_the_desktop_only(self) -> None:
        self.assertIn("/var/lib/private/headscale", load_config("desktop").persisting_dirs)
        for host in ("legion", "macbook", "deck"):
            self.assertNotIn("/var/lib/private/headscale", load_config(host).persisting_dirs)


if __name__ == "__main__":
    unittest.main()

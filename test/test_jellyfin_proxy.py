import http.server
import importlib
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from config.loader import load_config
from util.shell import PROJECT_ROOT
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")

UNIT = "x86-64-setup-jellyfin-proxy.service"
CADDYFILE = PROJECT_ROOT / "config/app/Jellyfin/jellyfin_proxy.Caddyfile"
SECRET = "Abc0123456789_-Abc0123456789_-xyz"
CREDENTIALS = f"/run/credentials/{UNIT}/"


def _directives(path: Path) -> list[str]:
    """The Caddyfile's lines, without comments and indentation."""
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def _admin_pattern() -> re.Pattern[str]:
    line = next(line for line in _directives(CADDYFILE) if line.startswith("@admin "))
    return re.compile(line.split(" ", 2)[2])


class InstallTests(unittest.TestCase):
    def _install(self, secret: str | None):
        build_context = fake_build()
        build = build_context.__enter__()
        self.addCleanup(build_context.__exit__, None, None, None)
        with tempfile.TemporaryDirectory() as secrets:
            path = Path(secrets) / "jellyfin_path"
            if secret is not None:
                path.write_text(secret + "\n")
            with patch.object(services, "JELLYFIN_PATH", path):
                with self.assertLogs(services.logger, "WARNING") if secret is None else nullcontext():
                    services.setup_jellyfin_proxy()
        return build

    def test_the_secret_is_installed_root_only(self) -> None:
        build = self._install(SECRET)
        env = build.path("/etc/x86-64-setup/jellyfin_proxy.env")
        self.assertEqual(env.read_text(), f"JELLYFIN_PATH={SECRET}\n")
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            build.read("/etc/x86-64-setup/jellyfin_proxy.Caddyfile"), CADDYFILE.read_text()
        )
        self.assertTrue(
            build.path(f"/etc/systemd/system/multi-user.target.wants/{UNIT}").is_symlink()
        )

    def test_without_the_secret_nothing_is_exposed(self) -> None:
        build = self._install(None)
        self.assertFalse(build.path("/etc/x86-64-setup/jellyfin_proxy.env").exists())
        # The unit stays (the certificate job restarts it) and skips itself
        unit = build.read(f"/etc/systemd/system/{UNIT}")
        self.assertIn("ConditionPathExists=/etc/x86-64-setup/jellyfin_proxy.env", unit)

    def test_a_short_or_unsafe_secret_is_refused(self) -> None:
        for secret in ("short", "a" * 31, "a" * 40 + "/", "a" * 40 + "}", "a" * 40 + '"'):
            with self.subTest(secret=secret), tempfile.TemporaryDirectory() as secrets:
                path = Path(secrets) / "jellyfin_path"
                path.write_text(secret)
                with (
                    patch.object(services, "JELLYFIN_PATH", path),
                    fake_build() as build,
                    self.assertLogs(services.logger, "WARNING"),
                ):
                    services.setup_jellyfin_proxy()
                    self.assertFalse(build.path("/etc/x86-64-setup/jellyfin_proxy.env").exists())

    def test_the_unit_is_sandboxed_and_gets_the_certificate(self) -> None:
        build = self._install(SECRET)
        unit = build.read(f"/etc/systemd/system/{UNIT}").splitlines()
        for line in (
            "DynamicUser=yes",
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "PrivateTmp=yes",
            "PrivateDevices=yes",
            "CapabilityBoundingSet=",
            "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
            "RestrictNamespaces=yes",
            "MemoryDenyWriteExecute=yes",
            "SystemCallFilter=@system-service",
            "EnvironmentFile=/etc/x86-64-setup/jellyfin_proxy.env",
            "WantedBy=multi-user.target",
            "LoadCredential=cert:/var/lib/x86-64-setup-headscale-cert/certificates/"
            "headscale.maximilien.leclei.net.crt",
            "LoadCredential=key:/var/lib/x86-64-setup-headscale-cert/certificates/"
            "headscale.maximilien.leclei.net.key",
        ):
            self.assertIn(line, unit)
        self.assertFalse([line for line in unit if line.startswith("AmbientCapabilities=CAP")])

    def test_a_renewed_certificate_restarts_the_proxy(self) -> None:
        script = (PROJECT_ROOT / "config/app/Headscale/headscale_cert.sh").read_text()
        hook = re.search(r'--deploy-hook "([^"]+)"', script).group(1)
        self.assertIn(UNIT, hook.split())

    def test_caddy_is_on_the_desktop_only(self) -> None:
        self.assertIn("caddy", load_config("desktop").packages.extra)
        for host in ("legion", "macbook", "deck"):
            self.assertNotIn("caddy", load_config(host).packages.extra)

    def test_the_build_installs_it_on_the_desktop(self) -> None:
        source = (PROJECT_ROOT / "build/n_setup_apps.py").read_text()
        desktop = source.split('if hostname == "desktop":', 1)[1].split("else:", 1)[0]
        self.assertIn("services.setup_jellyfin_proxy()", desktop)


class CaddyfileTests(unittest.TestCase):
    def test_no_acme_no_admin_endpoint_no_other_listener(self) -> None:
        lines = _directives(CADDYFILE)
        for line in ("admin off", "auto_https off", "protocols h1 h2", ":8920 {"):
            self.assertIn(line, lines)
        # One site, port 8920: no other address, nothing that would start ACME
        self.assertEqual([line for line in lines if line.startswith((":", "http"))], [":8920 {"])
        self.assertNotIn("acme", CADDYFILE.read_text().lower().replace("no acme", ""))
        tls = next(line for line in lines if line.startswith("tls "))
        self.assertEqual(tls.split()[1:3], [CREDENTIALS + "cert", CREDENTIALS + "key"])

    def test_only_the_secret_path_is_proxied(self) -> None:
        text = CADDYFILE.read_text()
        self.assertIn(
            '@jellyfin expression `{path} == "/{$JELLYFIN_PATH}" '
            '|| {path}.startsWith("/{$JELLYFIN_PATH}/")`',
            text,
        )
        self.assertEqual(text.count("reverse_proxy"), 1)
        lines = _directives(CADDYFILE)
        proxied = lines.index("handle @jellyfin {")
        self.assertGreater(lines.index("reverse_proxy 127.0.0.1:8096 {"), proxied)
        # Everything else: an empty 404
        self.assertEqual(lines[lines.index("handle {") + 1], "respond 404")
        # Path unchanged: no rewrite, no prefix stripped
        for directive in ("uri ", "rewrite ", "handle_path "):
            self.assertFalse([line for line in lines if line.startswith(directive)], directive)

    def test_nothing_says_what_runs_here(self) -> None:
        self.assertIn("-Server", _directives(CADDYFILE))

    def test_the_administration_api_is_blocked_whatever_the_case(self) -> None:
        admin = _admin_pattern()
        blocked = (
            "System/Configuration", "System/Configuration/encoding", "system/restart",
            "SYSTEM/SHUTDOWN", "System/Logs/log.txt", "System/ActivityLog/Entries",
            "Plugins", "plugins/abc/1.0/Disable", "Packages/Installed/x", "Repositories",
            "ScheduledTasks/Running/abc", "Startup/User", "Auth/Keys", "auth/keys/abc",
            "Auth/Providers", "Devices", "Devices/Options", "Library/VirtualFolders",
            "library/virtualfolders/Paths", "Library/Refresh", "Environment/DirectoryContents",
            "Users/New", "Users/abc/Policy", "users/ABC/policy/", "Backup/Create",
            "LiveTv/TunerHosts",
        )
        allowed = (
            "", "web/index.html", "socket", "System/Info/Public", "System/Info",
            "System/Ping", "Users/AuthenticateByName", "Users/abc/Items", "Users/Me",
            "Users/abc/Configuration", "Items/abc/Images/Primary", "Videos/abc/stream.mkv",
            "Videos/abc/master.m3u8", "Sessions/Playing/Progress", "Branding/Configuration",
            "QuickConnect/Initiate", "Shows/abc/Episodes", "DevicesX", "PluginsX",
        )
        for path in blocked:
            self.assertTrue(admin.search(f"/{SECRET}/{path}"), path)
        for path in allowed:
            self.assertFalse(admin.search(f"/{SECRET}/{path}"), path)

    def test_deleting_items_and_ambiguous_paths_are_refused(self) -> None:
        text = CADDYFILE.read_text()
        self.assertRegex(text, r"@delete_items \{\s*method DELETE\s*path_regexp \(\?i\)\^/\[\^/\]\+/Items")
        for fragment in ('"/."', '"//"', '"\\\\"', '"ı"', '"ſ"'):
            self.assertIn(f"{{path}}.contains({fragment})", text)
        lines = _directives(CADDYFILE)
        inside = lines[lines.index("handle @jellyfin {") + 1 : lines.index("reverse_proxy 127.0.0.1:8096 {")]
        self.assertEqual(
            inside,
            ["respond @ambiguous 404", "respond @admin 404", "respond @delete_items 404"],
        )


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(shutil.which("caddy"), "caddy is not installed")
class CaddyTests(unittest.TestCase):
    """The real Caddy with the Caddyfile, a throwaway certificate and a fake Jellyfin."""

    def test_caddy_adapts_the_caddyfile(self) -> None:
        result = subprocess.run(
            ["caddy", "adapt", "--config", str(CADDYFILE), "--adapter", "caddyfile"],
            capture_output=True, text=True, env={**os.environ, "JELLYFIN_PATH": SECRET},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'== \\"/{SECRET}\\"', result.stdout)

    def test_routing(self) -> None:
        backend_port, proxy_port = _free_port(), _free_port()
        seen: list[tuple[str, str, str | None]] = []

        class Jellyfin(http.server.BaseHTTPRequestHandler):
            def answer(self) -> None:
                seen.append((self.command, self.path, self.headers.get("X-Forwarded-For")))
                self.send_response(200)
                self.send_header("Server", "Kestrel")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            do_GET = do_POST = do_DELETE = answer

            def log_message(self, *_) -> None:
                pass

        backend = http.server.ThreadingHTTPServer(("127.0.0.1", backend_port), Jellyfin)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        self.addCleanup(backend.shutdown)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                 "ec_paramgen_curve:prime256v1", "-days", "1", "-nodes", "-subj", "/CN=test",
                 "-keyout", str(folder / "key"), "-out", str(folder / "cert")],
                check=True, capture_output=True,
            )
            config = (
                CADDYFILE.read_text()
                .replace(CREDENTIALS, f"{folder}/")
                .replace(":8920 {", f":{proxy_port} {{")
                .replace("127.0.0.1:8096", f"127.0.0.1:{backend_port}")
            )
            (folder / "Caddyfile").write_text(config)
            env = {**os.environ, "JELLYFIN_PATH": SECRET, "XDG_DATA_HOME": directory,
                   "XDG_CONFIG_HOME": directory, "HOME": directory}
            caddy = subprocess.Popen(
                ["caddy", "run", "--config", str(folder / "Caddyfile"), "--adapter", "caddyfile"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            self.addCleanup(caddy.wait)
            self.addCleanup(caddy.terminate)
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE

            def get(path: str, method: str = "GET", headers: dict | None = None):
                request = urllib.request.Request(
                    f"https://127.0.0.1:{proxy_port}{path}", method=method, headers=headers or {}
                )
                try:
                    with urllib.request.urlopen(request, context=context, timeout=5) as response:
                        return response.status, response.headers, response.read()
                except urllib.error.HTTPError as error:
                    return error.code, error.headers, error.read()

            for _ in range(100):
                try:
                    get("/")
                    break
                except urllib.error.URLError:
                    time.sleep(0.05)

            for path, method in (
                ("/", "GET"), ("/web/index.html", "GET"), ("/socket", "GET"),
                (f"/{SECRET.lower()}/web/", "GET"), (f"/{SECRET}x/web/", "GET"),
                (f"/{SECRET}/System/Configuration", "GET"),
                (f"/{SECRET}/system/restart", "POST"),
                (f"/{SECRET}/Users/abc/Policy", "POST"),
                (f"/{SECRET}/Items/abc", "DELETE"),
                (f"/{SECRET}/Items/../System/Configuration", "GET"),
                (f"/{SECRET}/Items/%2e%2e/System/Configuration", "GET"),
                (f"/{SECRET}//System/Configuration", "GET"),
                (f"/{SECRET}/%C5%BFystem/Configuration", "GET"),
                (f"/{SECRET}/Users/abc/Pol%C4%B1cy", "POST"),
            ):
                with self.subTest(path=path, method=method):
                    status, headers, body = get(path, method)
                    self.assertEqual(status, 404)
                    self.assertEqual(body, b"")
                    self.assertIsNone(headers.get("Server"))
            self.assertEqual(seen, [])

            for path, method in (
                (f"/{SECRET}", "GET"), (f"/{SECRET}/web/index.html", "GET"),
                (f"/{SECRET}/socket", "GET"), (f"/{SECRET}/Users/AuthenticateByName", "POST"),
                (f"/{SECRET}/Items/abc", "GET"), (f"/{SECRET}/Videos/abc/stream.mkv", "GET"),
            ):
                with self.subTest(path=path, method=method):
                    status, headers, body = get(path, method, {"X-Forwarded-For": "6.6.6.6"})
                    self.assertEqual((status, body), (200, b"ok"))
                    self.assertIsNone(headers.get("Server"))
            # Path unchanged; the client's own X-Forwarded-For replaced by its address
            self.assertEqual(seen[0], ("GET", f"/{SECRET}", "127.0.0.1"))
            self.assertEqual({forwarded for *_, forwarded in seen}, {"127.0.0.1"})


if __name__ == "__main__":
    unittest.main()

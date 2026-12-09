"""config/setup/post_install_check/post_install_check.py: x86-64-setup-check, what is missing or broken."""

import contextlib
import importlib.util
import io
import json
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.hosts import HOSTS
from test.test_build_smoke import _built_host

_ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location(
    "post_install_check", _ROOT / "config/setup/post_install_check/post_install_check.py"
)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

OK, PROBLEM, UNKNOWN = check.OK, check.PROBLEM, check.UNKNOWN


def statuses(results) -> dict[str, str]:
    return {result.name: result.status for result in results}


class FrameworkTests(unittest.TestCase):
    def test_a_check_that_raises_or_hangs_is_reported_and_the_others_still_run(self) -> None:
        def broken(config):
            raise RuntimeError("boom")

        def slow(config):
            time.sleep(5)

        def fine(config):
            return [check.ok("a", "fine"), check.problem("b", "broken", "fix it")]

        checks = [
            check.Check("One", broken),
            check.Check("Two", slow, timeout=0.1),
            check.Check("Three", fine),
            check.Check("Four", fine, applies=lambda config: False),
        ]
        found = check.run_checks({}, checks)

        self.assertEqual([area for area, _ in found], ["One", "Two", "Three", "Three"])
        self.assertEqual([r.status for _, r in found], [UNKNOWN, UNKNOWN, OK, PROBLEM])
        self.assertIn("boom", found[0][1].detail)
        self.assertIn("no answer", found[1][1].detail)

    def test_the_checklist_groups_by_area_and_gives_the_fix_of_a_problem(self) -> None:
        text = check.render([
            ("System", check.ok("units", "none")),
            ("System", check.problem("build", "stopped", "rebuild")),
            ("SSH", check.unknown("Codeberg", "no answer")),
        ], "legion")

        self.assertIn("System\n  ✓ units: none\n  ✗ build: stopped\n      → rebuild\n", text)
        self.assertIn("SSH\n  – Codeberg: no answer", text)
        self.assertTrue(text.endswith("1 problem"))

    def test_exit_status_and_json(self) -> None:
        checks = [check.Check("System", lambda config: check.problem("x", "broken", "fix"))]
        with TemporaryDirectory() as work:
            settings = Path(work) / "settings"
            settings.write_text(json.dumps({"host": "deck", "hub": False}))
            output = io.StringIO()
            with patch.object(check, "CHECKS", checks), contextlib.redirect_stdout(output):
                status = check.main(["--json", "--config", str(settings)])
        report = json.loads(output.getvalue())

        self.assertEqual(status, 1)
        self.assertEqual(report["host"], "deck")
        self.assertEqual(report["problems"], 1)
        self.assertEqual(report["results"][0], {"area": "System", "name": "x", "status": PROBLEM, "detail": "broken", "fix": "fix"})

    def test_nothing_wrong_exits_0(self) -> None:
        checks = [check.Check("System", lambda config: check.unknown("x", "can't tell"))]
        with patch.object(check, "CHECKS", checks), contextlib.redirect_stdout(io.StringIO()):
            with TemporaryDirectory() as work:
                settings = Path(work) / "settings"
                settings.write_text("{}")
                self.assertEqual(check.main(["--config", str(settings), "--json"]), 1)  # {}: no settings
                settings.write_text('{"host": "deck"}')
                self.assertEqual(check.main(["--config", str(settings)]), 0)

    def test_host_specific_checks_follow_the_settings(self) -> None:
        def areas(config):
            return {c.area for c in check.CHECKS if c.applies(config)}

        hub = areas({"hub": True, "llm_direct_link": {"interface": "enp16s0", "address": "10.42.0.1/24"}})
        laptop = areas({"hub": False})

        self.assertTrue({"Headscale", "Jellyfin", "Syncthing", "Cable link to the other LLM machine"} <= hub)
        self.assertNotIn("Clipboard Sync", hub)
        self.assertFalse({"Headscale", "Jellyfin", "Syncthing", "Cable link to the other LLM machine"} & laptop)
        self.assertIn("Clipboard Sync", laptop)


class ParsingTests(unittest.TestCase):
    def test_systemctl_show(self) -> None:
        props = check.parse_properties("Result=success\nExecMainExitTimestamp=@1796250000\nDescription=a=b\n")
        self.assertEqual(props["Description"], "a=b")
        self.assertEqual(check.unix_time(props["ExecMainExitTimestamp"]), 1796250000)
        self.assertIsNone(check.unix_time(""))

    def test_a_one_shot_units_last_run(self) -> None:
        now = 1796250000
        self.assertEqual(check.run_result("x", "u", {"LoadState": "not-found"}, False, now).status, PROBLEM)
        self.assertEqual(check.run_result("x", "u", {"Result": "exit-code", "ActiveState": "failed"}, False, now).status, PROBLEM)
        self.assertEqual(check.run_result("x", "u", {"Result": "success", "ExecMainExitTimestamp": ""}, False, now).status, UNKNOWN)
        ran = check.run_result("x", "u", {"Result": "success", "ExecMainExitTimestamp": f"@{now - 600}"}, False, now)
        self.assertEqual((ran.status, ran.detail), (OK, "u succeeded 10 min ago"))

    def test_failed_units(self) -> None:
        listing = "● drkonqi-coredump-pickup.service loaded failed failed Consume\nfoo.timer loaded failed failed Foo\n"
        self.assertEqual(check.failed_units(listing), ["drkonqi-coredump-pickup.service", "foo.timer"])
        self.assertEqual(check.failed_units(""), [])

    def test_ssh_config_addresses(self) -> None:
        text = (
            "Host *\n  StrictHostKeyChecking accept-new\n\n"
            "Host fir narval\n  ControlMaster auto\n\n"
            "Host deck\n  HostName 100.64.0.3\n  User max\n\n"
            "Host desktop\n  HostName 100.64.0.1\n"
        )
        self.assertEqual(check.ssh_addresses(text), {"deck": "100.64.0.3", "desktop": "100.64.0.1"})

    def test_persisted_folders_and_mount_points(self) -> None:
        script = '#!/bin/bash\nCURRENT_DIRS=(\n    "/var/lib/tailscale"\n    "/home/max/.cache/containers/"\n)\nmkdir -p "/persist/x"\n'
        self.assertEqual(check.persisted_dirs(script), ["/var/lib/tailscale", "/home/max/.cache/containers"])
        mountinfo = (
            "36 1 0:32 /@ / rw - btrfs /dev/mapper/root rw\n"
            "80 36 0:32 /@persist/home/max/x /home/max/consume\\040Windows rw - btrfs /dev/mapper/root rw\n"
        )
        self.assertEqual(check.mount_points(mountinfo), {"/", "/home/max/consume Windows"})

    def test_build_log(self) -> None:
        names = ["x86-64-setup-update-20261202-165455-1.log", "x86-64-setup-install-20261201-090000-22.log"]
        self.assertEqual(sorted(names, key=lambda n: check.build_log_time(Path(n)))[-1], names[0])
        self.assertEqual(check.build_outcome("...\nINFO __main__: Arch update build complete; finalizing boot files\n"), "complete")
        self.assertEqual(
            check.build_outcome("ERROR __main__: Build stopped: Command failed with exit status 1: paru\n"),
            "Command failed with exit status 1: paru",
        )
        self.assertIsNone(check.build_outcome("INFO step h\n"))
        log = (
            "2026-12-02 16:54:55,685 WARNING build.nb_setup_app_services: /x/secrets/krdp_password missing: no remote screens\n"
            "2026-12-02 16:54:56,000 WARNING build.h_install_packages: paru failed; retrying\n"
        )
        self.assertEqual(check.build_warnings(log), ["/x/secrets/krdp_password missing: no remote screens"])

    def test_last_backup(self) -> None:
        packed = time.mktime((2026, 12, 2, 2, 30, 0, 0, 0, -1))
        uploaded = "desktop-2026-11-25_0230-full.tar.zst\ndesktop-2026-12-02_0230-incr.tar.zst\n"
        self.assertEqual(check.last_backup(uploaded, packed + 3600).status, OK)
        self.assertEqual(check.last_backup(uploaded, packed + 3 * 86400).status, PROBLEM)
        self.assertEqual(check.last_backup("", packed).status, PROBLEM)

    def test_codeberg_answer(self) -> None:
        self.assertEqual(check.codeberg_result("Hi there, max! You've successfully authenticated with the key named x").status, OK)
        self.assertEqual(check.codeberg_result("git@codeberg.org: Permission denied (publickey).").status, PROBLEM)
        self.assertEqual(check.codeberg_result("Host key verification failed.").status, UNKNOWN)
        self.assertEqual(check.codeberg_result("").status, UNKNOWN)

    def test_proton_drive_status(self) -> None:
        signed_out = check.proton_drive_status({"loggedIn": False})
        self.assertEqual([r.status for r in signed_out], [PROBLEM])
        fine = {
            "loggedIn": True, "state": "idle", "lastError": None, "lastSyncAt": time.time() * 1000,
            "account": {"email": "a@b"}, "settings": {"paused": False},
            "stats": {"unresolvedConflicts": 0, "errorItems": 0},
        }
        self.assertEqual(statuses(check.proton_drive_status(fine)), {"signed in": OK, "sync": OK, "conflicts": OK})
        troubled = {**fine, "settings": {"paused": True}, "stats": {"unresolvedConflicts": 2, "errorItems": 0}, "diskFull": {"free": 0}}
        self.assertEqual(
            statuses(check.proton_drive_status(troubled)),
            {"signed in": OK, "sync": PROBLEM, "conflicts": PROBLEM, "diskFull": PROBLEM},
        )

    def test_tailscale(self) -> None:
        addresses = {"desktop": "100.64.0.1", "legion": "100.64.0.2", "deck": "100.64.0.3"}
        status = {
            "BackendState": "Running",
            "Self": {"TailscaleIPs": ["100.64.0.2", "fd7a::2"]},
            "Peer": {
                "k1": {"TailscaleIPs": ["100.64.0.1"], "Online": True},
                "k2": {"TailscaleIPs": ["100.64.0.3"], "Online": False},
            },
        }
        results = check.tailscale_results(status, "legion", ["desktop", "macbook", "deck", "legion"], addresses)
        self.assertEqual(statuses(results), {"address": OK, "peer desktop": OK, "peer deck": UNKNOWN})

        moved = {**status, "Self": {"TailscaleIPs": ["100.64.0.9"]}, "Peer": {}}
        results = check.tailscale_results(moved, "legion", ["desktop", "legion"], addresses)
        self.assertEqual(statuses(results), {"address": PROBLEM, "peer desktop": PROBLEM})

        stopped = check.tailscale_results({"BackendState": "NeedsLogin"}, "legion", [], addresses)
        self.assertEqual(stopped[0].status, PROBLEM)
        self.assertIn("tailscale up", stopped[0].fix)

    def test_syncthing_devices(self) -> None:
        now = time.time()
        expected = {"phone": "P", "tablet": "T", "tv": "V", "old": "O", "new": "N"}
        stats = {"T": {"lastSeen": "2026-01-01T00:00:00-05:00"}, "V": {"lastSeen": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now - 3600))}}
        results = check.syncthing_devices(expected, {"P", "T", "V", "O"}, {"P": {"connected": True}}, stats, now)
        self.assertEqual(
            statuses(results),
            {"device phone": OK, "device tablet": PROBLEM, "device tv": UNKNOWN, "device old": PROBLEM, "device new": PROBLEM},
        )

    def test_certificate_days(self) -> None:
        self.assertEqual(check.certificate_result(60).status, OK)
        self.assertEqual(check.certificate_result(19).status, PROBLEM)

    def test_router_port_mappings(self) -> None:
        mapped = (
            "<u:GetSpecificPortMappingEntryResponse><NewInternalPort>8443</NewInternalPort>"
            "<NewInternalClient>192.168.2.12</NewInternalClient></u:GetSpecificPortMappingEntryResponse>"
        )
        absent = "<s:Fault><detail><UPnPError><errorCode>714</errorCode></UPnPError></detail></s:Fault>"
        url = "http://192.168.2.1:49152/x/upnp/control/WANPPPConn1"
        with patch.object(check, "soap", return_value=mapped) as soap:
            self.assertEqual(check.upnp_mapping(url, "8443"), "192.168.2.12")
            self.assertIn("WANPPPConnection", soap.call_args.args[1])
        with patch.object(check, "soap", return_value=absent) as soap:
            self.assertIsNone(check.upnp_mapping(url, "8443"))
            self.assertEqual(soap.call_count, 1)
        with patch.object(check, "soap", side_effect=["<s:Fault>401</s:Fault>", mapped]) as soap:
            self.assertEqual(check.upnp_mapping("http://r/ctl/IPConn", "1765"), "192.168.2.12")
            self.assertEqual([c.args[1].rsplit(":", 2)[1] for c in soap.call_args_list], ["WANIPConnection", "WANPPPConnection"])

    def test_headscale_ddns_names_and_ports_come_from_its_script(self) -> None:
        with patch.object(check, "DDNS_SCRIPT", _ROOT / "config/app/Headscale/headscale_ddns.py"):
            ddns = check.ddns_module()
        self.assertIn("8443", ddns.PORTS)
        self.assertEqual(f"{ddns.SUBDOMAINS[0]}.{ddns.DOMAIN}", "headscale.maximilien.leclei.net")

    def test_jellyfin(self) -> None:
        self.assertEqual(check.jellyfin_wizard({"StartupWizardCompleted": True, "Version": "12"}).status, OK)
        self.assertEqual(check.jellyfin_wizard({"StartupWizardCompleted": False}).status, PROBLEM)
        with TemporaryDirectory() as work:
            database = Path(work) / "jellyfin.db"
            with contextlib.closing(sqlite3.connect(database)) as db:
                db.execute("CREATE TABLE Users (Username TEXT)")
                db.execute("INSERT INTO Users VALUES ('admin')")
                db.commit()
            self.assertEqual(check.jellyfin_users(database).status, PROBLEM)
            with contextlib.closing(sqlite3.connect(database)) as db:
                db.execute("INSERT INTO Users VALUES ('max')")
                db.commit()
            self.assertEqual(check.jellyfin_users(database).status, OK)
            self.assertEqual(check.jellyfin_users(Path(work) / "none.db").status, UNKNOWN)

    def test_device_lists(self) -> None:
        with TemporaryDirectory() as work:
            devices = Path(work) / "devices"
            self.assertEqual(check.device_list("d", devices, "how").status, PROBLEM)
            devices.write_text("")
            self.assertEqual(check.device_list("d", devices, "how").status, PROBLEM)
            devices.write_text("phone-23\ntablet\n")
            self.assertEqual(check.device_list("d", devices, "how").detail, "2: phone-23, tablet")

    def test_git_checkouts_without_git(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "produce/a/.git").mkdir(parents=True)
            (folder / "produce/b").mkdir(parents=True)
            recorded = {"produce/a", "produce/b", "produce/not-here"}
            self.assertEqual(check.git_checkouts_without_git(folder, recorded), ["produce/b"])


class MachineStateCheckTests(unittest.TestCase):
    def test_items_marks_and_their_persistence(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            marks, secrets = root / "marks", root / "secrets"
            key, node, devices = root / "home/.ssh/id_ed25519", root / "tailscaled.state", root / "devices"
            key.parent.mkdir(parents=True)
            key.write_text("key")
            marks.mkdir()
            for path, how in ((key, "restored"), (devices, "own")):
                (marks / (str(path).strip("/").replace("/", "#") + ".mark")).write_text(how + "\n")
            listing = root / "machine-state"
            listing.write_text(json.dumps({"host": "desktop", "secrets": str(secrets), "items": [str(key), str(node), str(devices)]}))
            script = root / "mount-persisting-dirs.sh"
            script.write_text(f'CURRENT_DIRS=(\n    "{marks}"\n)\n')
            # A week since the last save: nothing changed, which is no problem (saved on change only)
            props = {"Result": "success", "ExecMainExitTimestamp": f"@{time.time() - 7 * 86400}", "ActiveState": "active"}
            with (
                patch.object(check, "MACHINE_STATE", listing),
                patch.object(check, "MACHINE_STATE_MARKS", marks),
                patch.object(check, "MOUNT_SCRIPT", script),
                patch.object(check, "show", return_value=props),
            ):
                results = statuses(check.check_machine_state({}))
                script.write_text('CURRENT_DIRS=(\n    "/var/lib/tailscale"\n)\n')
                unpersisted = statuses(check.check_machine_state({}))

        self.assertEqual(results, {
            "restore at boot": OK,
            str(key): OK,
            str(node): PROBLEM,  # Not marked: not restored yet
            str(devices): PROBLEM,  # Its own, but gone
            "restore marks persisted": OK,
            "save on change": OK,
            "last save": OK,
        })
        self.assertEqual(unpersisted["restore marks persisted"], PROBLEM)


class InstallTests(unittest.TestCase):
    def test_every_host_gets_the_command_and_its_settings(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, config):
                command = build.path("/usr/local/bin/x86-64-setup-check")
                self.assertTrue(command.is_file())
                self.assertTrue(command.stat().st_mode & 0o111)
                settings = json.loads(build.read("/etc/x86-64-setup/post-install-check"))
                self.assertEqual(settings["host"], host)
                self.assertEqual(settings["llm_direct_link"], config.llm_direct_link)
                self.assertIn("private/secrets/login_password_hash", settings["secrets"])
                self.assertIn(f"private/secrets/disk_password/{host}.enc", settings["secrets"])
                # The hub's secrets only where the hub's services are installed
                hub = build.path("/etc/systemd/system/x86-64-setup-headscale.service").is_file()
                self.assertEqual(settings["hub"], hub)
                self.assertEqual("private/secrets/porkbun_api.json" in settings["secrets"], hub)
                self.assertEqual(f"private/secrets/clipboard_sync_devices/{host}.key" in settings["secrets"], not hub)


if __name__ == "__main__":
    unittest.main()

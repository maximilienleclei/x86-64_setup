import unittest

from util.local_package import recipe


class EasyAntiCheatServiceTests(unittest.TestCase):
    """The service is root and runs what Epic sends: what keeps it in its place stays."""

    def setUp(self) -> None:
        self.folder = recipe("easyanticheat-eos")
        self.service = (self.folder / "easyanticheat_eos.service").read_text().splitlines()

    def test_it_starts_in_the_easy_anti_cheat_boot_entry_alone(self) -> None:
        condition = "ConditionKernelCommandLine=lockdown=integrity"
        self.assertIn(condition, self.service)
        self.assertIn(condition, (self.folder / "easyanticheat_eos.socket").read_text().splitlines())

    def test_it_has_no_file_of_the_user_no_network_and_a_read_only_system(self) -> None:
        for line in ("ProtectSystem=strict", "ProtectHome=yes", "PrivateNetwork=yes", "PrivateDevices=yes",
                     "NoNewPrivileges=yes"):
            self.assertIn(line, self.service)

    def test_it_trusts_one_certificate_authority(self) -> None:
        self.assertIn("BindReadOnlyPaths=/usr/share/easyanticheat-eos/ca.pem:/etc/ssl/certs/ca-certificates.crt",
                      self.service)
        self.assertEqual((self.folder / "easyanticheat-ca.pem").read_text().count("BEGIN CERTIFICATE"), 1)


if __name__ == "__main__":
    unittest.main()

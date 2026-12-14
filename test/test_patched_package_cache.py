import os
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from util.local_package import recipe


class PatchedPackageCacheTests(unittest.TestCase):
    helper = Path(__file__).resolve().parents[1] / "config/setup/patched_packages/patched-cache.sh"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "patch").write_text("patch one")
        (self.root / "recipe").write_text("depends=(qt6-base)\nmakedepends=(extra-cmake-modules)\n")
        (self.root / "archive").write_bytes(b"test package archive")
        (self.root / "makepkg.conf").write_text('CFLAGS="-O2"\nMAKEFLAGS="-j4"\nOPTIONS=(strip !debug)\n')
        (self.root / "retry.conf").write_text("DLAGENTS=(curl)\n")

    def run_shell(self, body, **changes):
        env = dict(os.environ, TEST_ROOT=str(self.root), CACHE_HELPER=str(self.helper),
                   TEST_DEPS="qt6-base 6.10.0-1", TEST_CPU="znver4",
                   TEST_METADATA="kio 6.30.0-1.2", TEST_PACKAGE="kio")
        env.update(changes)
        setup = '''
set -euo pipefail
source "$CACHE_HELPER"
cache_package="$TEST_PACKAGE"
source_version=6.30.0-1.1
target_version=6.30.0-1.2
build_user=nonexistent-cache-test-user
patch_file="$TEST_ROOT/patch"
pkgbuild_template="$TEST_ROOT/recipe"
patched_cache_configs=("$TEST_ROOT/makepkg.conf" "$TEST_ROOT/retry.conf")
patch_hash=testhash
state_file="$TEST_ROOT/state"
cache_root="$TEST_ROOT/cache"
package_file="$TEST_ROOT/archive"
pacman() {
    if [[ "$1" == -Qp ]]; then printf '%s\n' "$TEST_METADATA";
    else
        shift
        for name in "$@"; do
            case "$name" in
                "${TEST_MISSING:-}") return 1 ;;
                qt6-base) printf '%s\n' "$TEST_DEPS" ;;
                gcc) printf 'gcc %s\n' "${TEST_COMPILER:-1}" ;;
                sh) printf 'bash 1\n' ;;
                *) printf '%s 1\n' "$name" ;;
            esac
        done
    fi
}
gcc() {
    # Like GCC's --help, the output follows the terminal width.
    printf '%s %s\n' "$TEST_CPU" "${COLUMNS:-unset}"
    if [[ -t 0 ]]; then printf 'tty\n'; fi
}
log() { :; }
cache_key=$(patched_cache_key)
cache_entry="$cache_root/$cache_key"
'''
        return subprocess.run(
            ["bash", "-c", setup + body, str(self.helper)],
            env=env, text=True, capture_output=True, check=True,
        ).stdout.strip()

    def test_cold_cache_then_reuse_without_installed_state(self):
        self.run_shell('! patched_cache_restore; patched_cache_store')
        self.assertFalse((self.root / "state").exists())
        self.run_shell('patched_cache_restore; patched_cache_state')
        self.assertIn("6.30.0-1.1|testhash|6.30.0-1.2|", (self.root / "state").read_text())

    def test_key_changes_with_build_inputs(self):
        first = self.run_shell('printf "%s" "$cache_key"')
        self.assertEqual(first, self.run_shell('printf "%s" "$cache_key"'))
        for changes in ({"TEST_CPU": "znver3"}, {"TEST_DEPS": "qt6-base 6.11.0-1"}):
            self.assertNotEqual(first, self.run_shell('printf "%s" "$cache_key"', **changes))
        (self.root / "patch").write_text("patch two")
        changed_patch = self.run_shell('printf "%s" "$cache_key"')
        self.assertNotEqual(first, changed_patch)
        (self.root / "recipe").write_text("depends=(qt6-base)\nmakedepends=(extra-cmake-modules)\n# recipe two\n")
        self.assertNotEqual(changed_patch, self.run_shell('printf "%s" "$cache_key"'))
        self.assertNotEqual(first, self.run_shell('source_version=6.31.0-1; patched_cache_key'))

    def test_key_ignores_terminal_width(self):
        narrow = self.run_shell('printf "%s" "$cache_key"', COLUMNS="80")
        self.assertEqual(narrow, self.run_shell('printf "%s" "$cache_key"', COLUMNS="110"))
        environment = {key: value for key, value in os.environ.items() if key != "COLUMNS"}
        with unittest.mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(narrow, self.run_shell('printf "%s" "$cache_key"'))

    def test_key_follows_compiler_flags_not_other_settings(self):
        key = self.run_shell('printf "%s" "$cache_key"')
        conf = self.root / "makepkg.conf"
        conf.write_text('# comment\nCFLAGS="-O2"\nMAKEFLAGS="-j16"\nOPTIONS=(strip !debug)\n')
        (self.root / "retry.conf").write_text("DLAGENTS=(wget)\n")
        self.assertEqual(key, self.run_shell('printf "%s" "$cache_key"'))
        for text in ('CFLAGS="-O3"\n', 'CFLAGS="-O2"\nOPTIONS=(strip debug)\n'):
            conf.write_text(text if "OPTIONS" in text else text + "OPTIONS=(strip !debug)\n")
            self.assertNotEqual(key, self.run_shell('printf "%s" "$cache_key"'))

    def test_key_ignores_file_names(self):
        key = self.run_shell('printf "%s" "$cache_key"')
        (self.root / "renamed-patch").write_text((self.root / "patch").read_text())
        self.assertEqual(key, self.run_shell('patch_file="$TEST_ROOT/renamed-patch"; patched_cache_key'))

    def test_corrupt_archive_rejected_and_replaced(self):
        self.run_shell('patched_cache_store; printf broken > "$cache_entry/package.pkg.tar"; ! patched_cache_restore')
        self.run_shell('patched_cache_store; patched_cache_restore')

    def test_only_direct_dependencies_and_toolchain_invalidate(self):
        key = self.run_shell('printf "%s" "$cache_key"')
        for change in ({"TEST_DEPS": "qt6-base 6.10.0-2"}, {"TEST_COMPILER": "2"}):
            self.assertNotEqual(key, self.run_shell('printf "%s" "$cache_key"', **change))
        dependencies = self.run_shell("patched_cache_dependencies").splitlines()
        # The recipe's depends and makedepends, the package and the toolchain;
        # indirect dependencies are not queried at all.
        self.assertEqual(sorted(name.split()[0] for name in dependencies), [
            "binutils", "extra-cmake-modules", "gcc", "gcc-libs",
            "glibc", "kio", "qt6-base",
        ])

    def test_virtual_dependency_resolves_to_its_provider(self):
        (self.root / "recipe").write_text("depends=(sh 'qt6-base>=6.10')\nmakedepends=()\n")
        dependencies = self.run_shell("patched_cache_dependencies")
        self.assertIn("bash 1", dependencies)
        self.assertIn("qt6-base 6.10.0-1", dependencies)

    def test_missing_dependency_aborts_key_generation(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_shell(':', TEST_MISSING="extra-cmake-modules")

    def test_wrong_package_metadata_is_rejected(self):
        self.run_shell('patched_cache_store')
        self.run_shell('! patched_cache_restore', TEST_METADATA="other-package 1.0-1")

    def test_plasma_nm_uses_a_separate_cache_key(self):
        kio_key = self.run_shell('patched_cache_store; printf "%s" "$cache_key"')
        plasma_key = self.run_shell(
            '! patched_cache_restore; patched_cache_store; patched_cache_restore; printf "%s" "$cache_key"',
            TEST_PACKAGE="plasma-nm", TEST_METADATA="plasma-nm 6.30.0-1.2",
        )
        self.assertNotEqual(kio_key, plasma_key)

    def test_failed_publish_does_not_create_state(self):
        self.run_shell('package_file="$TEST_ROOT/missing"; if (patched_cache_store); then exit 1; fi')
        self.assertFalse((self.root / "state").exists())

    def test_both_helper_cache_hit_branches_exit_successfully(self):
        for package in ("kio", "plasma-nm", "kdeplasma-addons", "kwin", "libplasma"):
            with self.subTest(package=package):
                helper = recipe(package) / f"x86-64-setup-patch-{package}"
                text = helper.read_text()
                branch = text[text.index("if patched_cache_restore; then"):text.index("source_hash=$")]
                branch = branch.replace("/usr/bin/pacman", "mock_pacman")
                result = subprocess.run(["bash", "-c", '''
set -euo pipefail
cache_entry=/unused
patched_cache_restore() { return 0; }
mock_pacman() { echo installed; }
patched_cache_state() { echo recorded; }
restart_kde_portal() { echo restarted; }
restart_plasmashell() { echo restarted; }
''' + branch + '\necho unexpected-fallthrough'], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("recorded", result.stdout)
                self.assertNotIn("unexpected-fallthrough", result.stdout)


if __name__ == "__main__":
    unittest.main()

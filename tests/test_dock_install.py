"""Run the actual Dock installer with host tools confined to a temporary home."""
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
import unittest


INSTALLER = Path(__file__).resolve().parents[1] / "scripts/install-dex-vox-dock.sh"
BUNDLE = "com.dexvox.dock-wrapper"


@unittest.skipUnless(Path("/bin/bash").is_file(), "installer requires Bash")
class DockInstallTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="dex-vox-installer-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "test home"
        self.repo = self.root / "repo"
        self.bin = self.root / "boundaries"
        self.app = self.home / "Applications/Dex Vox.app"
        self.prior = self.app / "Contents/old-marker"
        self.prior.parent.mkdir(parents=True)
        self.prior.write_text("preserve the old bundle")
        self.dock = self.root / "dock.tsv"
        self.trace = self.root / "dock.events"
        self.dock.write_text("Mail\tfile:///Applications/Mail.app/\tpersistentApps\tfixture\tcom.apple.mail\n")
        self.bin.mkdir()
        self.installer = self.repo / "scripts/install-dex-vox-dock.sh"
        self.installer.parent.mkdir(parents=True)
        dock_dir = self.repo / "macbook_client/dock"
        dock_dir.mkdir(parents=True)
        original = INSTALLER.read_text()
        for path, stub in (("/usr/libexec/PlistBuddy", self.bin / "PlistBuddy"),):
            self.assertEqual(original.count(path), 1)
            original = original.replace(path, shlex.quote(str(stub)))
        self.installer.write_text(original)
        (dock_dir / "icon.py").write_text("import pathlib, sys\npathlib.Path(sys.argv[1]).touch()\n")
        self.executable(dock_dir / "launch.sh", 'test "$1" = --check && exit "$CHECK_CODE"')
        self.executable(self.bin / "PlistBuddy", f"echo {BUNDLE}")
        self.executable(self.bin / "uname", "echo Darwin")
        for name in ("sips", "iconutil", "plutil"):
            self.executable(self.bin / name, "exit 0")
        self.executable(self.bin / "dockutil", """if [[ "$1" == --list ]]; then
    if [[ "$LIST_CODE" != 0 ]]; then exit "$LIST_CODE"; fi
    cat "$DOCK_TSV"
    exit 0
fi
printf '%s\n' "$*" >> "$DOCK_TRACE"
if [[ "$MUTATION_CODE" != 0 ]]; then exit "$MUTATION_CODE"; fi
if [[ "$UNCONFIRMED_DOCK" == 1 ]]; then exit 0; fi
if [[ "$1" == --remove ]]; then
    [[ "$2" == com.dexvox.dock-wrapper ]] || exit 96
    grep -v 'com.dexvox.dock-wrapper$' "$DOCK_TSV" > "$DOCK_TSV.new"
    mv "$DOCK_TSV.new" "$DOCK_TSV"
    shift 2
fi
[[ "$1" == --add ]] && [[ "$2" == "$HOME/Applications/Dex Vox.app" ]] || exit 97
printf 'Dex Vox\t%s/\tpersistentApps\tfixture\tcom.dexvox.dock-wrapper\n' "$CURRENT_URI" >> "$DOCK_TSV"
""")
        self.git("init")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=test@invalid", "commit", "-m", "fixture")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    @staticmethod
    def executable(path, content):
        path.write_text("#!/bin/bash\n" + content + "\n")
        path.chmod(0o755)

    def install(self, *args, mutation=0, check=0, listing=0, unconfirmed=False):
        return subprocess.run(
            ["/bin/bash", str(self.installer), *args],
            env={**os.environ, "HOME": str(self.home), "PATH": str(self.bin) + ":" + os.environ["PATH"],
                 "DOCK_TSV": str(self.dock), "DOCK_TRACE": str(self.trace),
                 "CURRENT_URI": self.app.as_uri(), "MUTATION_CODE": str(mutation),
                 "CHECK_CODE": str(check), "LIST_CODE": str(listing),
                 "UNCONFIRMED_DOCK": str(int(unconfirmed))},
            capture_output=True, text=True, timeout=10)

    def add_row(self, path):
        with self.dock.open("a") as fp:
            fp.write(f"Dex Vox\t{path}\tpersistentApps\tfixture\t{BUNDLE}\n")

    def test_dock_add_failure_restores_existing_app(self):
        result = self.install("--dock", mutation=42)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertTrue(self.prior.is_file(), "failed Dock update lost the previous wrapper")
        self.assertIn("Mail\t", self.dock.read_text())
        self.assertFalse(list(self.app.parent.glob(".dex-vox-stage.*")))

    def test_stale_same_bundle_entry_is_replaced_and_other_entry_preserved(self):
        stale = (self.home / "Downloads/old Dex Vox.app").as_uri()
        self.add_row(stale + "/")
        result = self.install("--dock")
        self.assertEqual(result.returncode, 0, result)
        rows = self.dock.read_text()
        self.assertNotIn(stale, rows)
        self.assertIn(self.app.as_uri() + "/\t", rows)
        self.assertIn("Mail\t", rows)
        self.assertEqual(rows.count(BUNDLE), 1)

    def test_exact_percent_encoded_entry_does_not_rewrite_dock(self):
        self.add_row(self.app.as_uri() + "/")
        result = self.install("--dock")
        self.assertEqual(result.returncode, 0, result)
        self.assertFalse(self.trace.exists())
        self.assertFalse(self.prior.exists())

    def test_unconfirmed_dock_write_is_not_install_success(self):
        result = self.install("--dock", unconfirmed=True)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertTrue(self.prior.is_file())

    def test_list_failure_does_not_touch_the_old_app_or_dock(self):
        result = self.install("--dock", listing=44)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertTrue(self.prior.is_file())
        self.assertFalse(self.trace.exists())

    def test_first_install_with_failed_dock_add_leaves_no_wrapper(self):
        self.prior.unlink()
        self.prior.parent.rmdir()
        self.app.rmdir()
        result = self.install("--dock", mutation=42)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertFalse(self.app.exists())
        self.assertFalse(list(self.app.parent.glob(".dex-vox-stage.*")))

    def test_ambiguous_entries_never_touch_the_dock_or_old_app(self):
        self.add_row(self.app.as_uri() + "/")
        self.add_row((self.home / "Downloads/old Dex Vox.app").as_uri() + "/")
        result = self.install("--dock")
        self.assertNotEqual(result.returncode, 0, result)
        self.assertIn("ambiguous", result.stderr)
        self.assertTrue(self.prior.is_file())
        self.assertFalse(self.trace.exists())

    def test_plain_absolute_path_stays_valid(self):
        self.add_row(str(self.app) + "/")
        result = self.install("--dock")
        self.assertEqual(result.returncode, 0, result)
        self.assertFalse(self.trace.exists())

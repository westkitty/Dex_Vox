import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cast_desk.chapter_export import ReadOnlyStudio, export_chapters
from cast_desk.scene_package import export_package, read_package
from cast_desk.studio import Problem, Studio, canonical_wav


class ChapterExportTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.studio = Studio(self.root / "data")
        self.output = self.root / "production"
        self.first, self.first_line = self._chapter("Opening fixture", 2400, 100)
        self.second, self.second_line = self._chapter("Closing fixture", 4800, 0)
        self.order = [self.second, self.first]

    def _chapter(self, title, samples, pause):
        sid = self.studio.add_scene(title)["id"]
        line = self.studio.add_line(sid, "codec", title, pause)["lines"][0]["id"]
        self.studio.import_take(line, title, canonical_wav(b"\x01\x00" * samples))
        return sid, line

    def _run(self, *, resume=False, order=None, max_new=None):
        return export_chapters(self.studio, self.order if order is None else order, self.output,
                               resume=resume, max_new=max_new)

    def _manifest(self):
        return json.loads((self.output / "manifest.json").read_text())

    def test_selected_order_exact_samples_checksums_and_restore_compatible(self):
        source = self.studio.db.read_bytes()
        result = self._run()
        self.assertTrue(result["complete"])
        self.assertEqual(source, self.studio.db.read_bytes())
        manifest = self._manifest()
        self.assertEqual([c["scene_id"] for c in manifest["chapters"]], self.order)
        self.assertEqual([(c["start_sample"], c["end_sample"]) for c in manifest["chapters"]],
                         [(0, 4800), (4800, 9600)])
        for chapter in manifest["chapters"]:
            path = self.output / chapter["file"]
            with path.open("rb") as fh:
                result = read_package(fh)
            self.assertEqual(chapter["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(chapter["revision"], result["timing"]["revision"])
            self.assertEqual(chapter["scene_id"], result["timing"]["scene_id"])

    def test_resume_after_interruption_keeps_proven_chapter_bytes_and_identity(self):
        def interrupt(*args):
            if args[1] == self.first:
                raise InterruptedError("Synthetic interrupted exporter")
            return export_package(*args)

        with patch("cast_desk.chapter_export.export_package", side_effect=interrupt):
            with self.assertRaises(InterruptedError):
                self._run()
        previously = self.output / "chapter-001.zip"
        receipt = self.output / "chapter-001.sha256.json"
        before = previously.stat(), previously.read_bytes(), receipt.read_bytes()
        self.assertFalse((self.output / "manifest.json").exists())
        self.assertFalse((self.output / "chapter-002.zip").exists())

        result = self._run(resume=True)
        self.assertTrue(result["complete"])
        self.assertEqual(result["written"], 1)
        self.assertEqual((previously.stat().st_ino, previously.stat().st_mtime_ns),
                         (before[0].st_ino, before[0].st_mtime_ns))
        self.assertEqual(previously.read_bytes(), before[1])
        self.assertEqual(receipt.read_bytes(), before[2])

    def test_resume_validates_order_revisions_and_nonoverwrite_manifest(self):
        self.assertFalse(self._run(max_new=1)["complete"])
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        with self.assertRaisesRegex(Problem, "order|changed"):
            self._run(resume=True, order=list(reversed(self.order)))
        self.studio.import_take(self.first_line, "Newly chosen wording.", canonical_wav(b"\x02\x00" * 2400))
        with self.assertRaisesRegex(Problem, "order|changed"):
            self._run(resume=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir()})

    def test_bare_zip_after_interruption_is_verified_before_resuming(self):
        self._run(max_new=1)
        receipt = self.output / "chapter-001.sha256.json"
        receipt.unlink()
        result = self._run(resume=True)
        self.assertTrue(result["complete"])
        self.assertEqual(result["written"], 1)
        self.assertTrue(receipt.is_file())

    def test_tampering_refused_even_when_resume_true(self):
        self._run(max_new=1)
        selected = self.output / "chapter-001.zip"
        selected.write_bytes(selected.read_bytes() + b"forged trailing bytes")
        with self.assertRaisesRegex(Problem, "checksum|changed"):
            self._run(resume=True)
        self.assertFalse((self.output / "chapter-002.zip").exists())
        self.assertFalse((self.output / "manifest.json").exists())

    def test_existing_unrelated_folder_or_incomplete_input_is_not_touched(self):
        self.output.mkdir()
        existing = self.output / "keep.txt"
        existing.write_bytes(b"Unrelated file")
        with self.assertRaises((OSError, Problem)):
            self._run()
        with self.assertRaises((OSError, Problem)):
            self._run(resume=True)
        self.assertEqual(list(self.output.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"Unrelated file")
        with self.assertRaisesRegex(Problem, "playable"):
            self._run(order=["the-empty-box"])
        self.assertEqual(list(self.output.iterdir()), [existing])

    def test_cli_reads_database_without_writing_source_or_reusing_existing_output(self):
        before = self.studio.db.read_bytes()
        base = [sys.executable, "-m", "cast_desk.chapter_export", "--data", str(self.studio.root)]
        listed = subprocess.run(base + ["--list-scenes"], capture_output=True, text=True, timeout=12, check=True)
        self.assertIn({"id": self.first, "title": "Opening fixture"}, json.loads(listed.stdout))
        command = base + ["--output", str(self.output), "Closing fixture", "Opening fixture"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=12, check=True)
        self.assertTrue(json.loads(result.stdout)["complete"])
        self.assertEqual(self.studio.db.read_bytes(), before)
        inode = (self.output / "manifest.json").stat().st_ino
        result = subprocess.run(command, capture_output=True, text=True, timeout=12)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.output / "manifest.json").stat().st_ino, inode)

    def test_cli_never_guesses_an_ambiguous_title(self):
        self._chapter("Opening fixture", 2400, 0)
        result = subprocess.run([sys.executable, "-m", "cast_desk.chapter_export",
                                 "--data", str(self.studio.root), "--output", str(self.output),
                                 "Opening fixture"], capture_output=True, text=True, timeout=12)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--list-scenes", result.stderr)
        self.assertFalse(self.output.exists())

    def test_final_manifest_tamper_is_refused_without_rewriting(self):
        self._run()
        document = self._manifest()
        document["chapters"].reverse()
        manifest = self.output / "manifest.json"
        manifest.write_text(json.dumps(document))
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        with self.assertRaisesRegex(Problem, "final manifest"):
            self._run(resume=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir()})

    def test_nonprivate_resume_is_refused_before_reading_plan(self):
        self._run(max_new=1)
        self.output.chmod(0o750)
        with patch("cast_desk.chapter_export._read_json", side_effect=AssertionError("Private plan was opened")):
            with self.assertRaisesRegex(Problem, "owned by you and private"):
                self._run(resume=True)
        self.assertFalse((self.output / "chapter-002.zip").exists())

    def test_database_symlink_is_refused_without_reading_database(self):
        other = self.root / "linked-data"
        other.mkdir()
        (other / self.studio.db.name).symlink_to(self.studio.db)
        with self.assertRaisesRegex(Problem, "not a symlink"):
            ReadOnlyStudio(other)

    def test_destination_under_git_root_or_linked_worktree_is_refused_before_mkdir(self):
        for marker in ("directory", "file"):
            with self.subTest(marker=marker):
                repo = self.root / marker
                repo.mkdir()
                if marker == "directory":
                    (repo / ".git").mkdir()
                    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
                else:
                    (repo / ".git").write_text("gitdir: /fixture/worktrees/temp\n")
                parent = repo / "subfolder"
                parent.mkdir()
                alias = self.root / (marker + "-alias")
                alias.symlink_to(parent, target_is_directory=True)
                for folder in (parent, alias):
                    target = folder / "private-chapters"
                    with self.assertRaisesRegex(Problem, "Git worktree"):
                        export_chapters(self.studio, self.order, target)
                    self.assertFalse(target.exists())

    def test_git_parent_resume_refuses_before_reading_existing_plan(self):
        self._run(max_new=1)
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        with patch("cast_desk.chapter_export._read_json", side_effect=AssertionError("Private plan was read")):
            with self.assertRaisesRegex(Problem, "Git worktree"):
                self._run(resume=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir()})

    def test_final_symlink_output_is_still_refused_even_outside_git(self):
        self._run(max_new=1)
        alias = self.root / "output-alias"
        alias.symlink_to(self.output, target_is_directory=True)
        with self.assertRaisesRegex(Problem, "symlink"):
            export_chapters(self.studio, self.order, alias, resume=True)
        self.assertFalse((self.output / "chapter-002.zip").exists())

    def test_low_free_space_blocks_remaining_zip_and_preserves_completed_chapter(self):
        self._run(max_new=1)
        before = {p.name: p.read_bytes() for p in self.output.iterdir()}
        with patch("cast_desk.chapter_export.disk_usage", return_value=SimpleNamespace(free=101 * 1024 * 1024)):
            with patch("cast_desk.chapter_export.export_package", side_effect=AssertionError("ZIP started")):
                with self.assertRaisesRegex(Problem, "free disk space"):
                    self._run(resume=True)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.output.iterdir()})

    def test_low_space_cannot_regenerate_orphan_but_can_verify_completed_delivery(self):
        self._run()
        first = self.output / "chapter-001.sha256.json"
        receipt = first.read_bytes()
        with patch("cast_desk.chapter_export.disk_usage", return_value=SimpleNamespace(free=0)):
            with patch("cast_desk.chapter_export.export_package", side_effect=AssertionError("ZIP started")):
                self.assertTrue(self._run(resume=True)["complete"])
                first.unlink()
                with self.assertRaisesRegex(Problem, "free disk space"):
                    self._run(resume=True)
                self.assertFalse(first.exists())
                first.write_bytes(receipt)

    def test_symlink_and_external_zip_are_never_overwritten(self):
        self._run(max_new=1)
        external = self.root / "do-not-touch"
        external.write_bytes(b"Unchanged")
        os.symlink(external, self.output / "chapter-002.zip")
        with self.assertRaises((OSError, Problem)):
            self._run(resume=True)
        self.assertEqual(external.read_bytes(), b"Unchanged")

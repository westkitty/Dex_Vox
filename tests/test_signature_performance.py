"""Recording Desk signature reference tests: fixtures and owner-private temp data only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cast_desk.profiles import ProfileStore
from cast_desk.signature_performance import SignatureLibrary
from cast_desk.studio import CAST, Problem, RATE, Studio, canonical_wav


class SignaturePerformanceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.studio = Studio(self.root)
        self.profiles = ProfileStore(self.root)
        self.library = SignatureLibrary(self.root, self.profiles)
        self.character = "codec"
        self.scene = self.studio.add_scene("Reference scene")["id"]
        self.line = self.studio.add_line(self.scene, self.character, "Private fixture wording.", 0)["lines"][-1]["id"]
        self.raw = canonical_wav(b"\x10\x00" * RATE)
        self.take = self.studio.import_take(self.line, "Private fixture wording.", self.raw)
        self.digest = hashlib.sha256(self.raw).hexdigest()
        self.revision = self.library.candidates(self.character)["revision"]

    def register(self, **changes):
        args = {"expected_sha": self.digest, "expected_revision": self.revision, "reviewed": True, **changes}
        return self.library.register(self.character, self.take, "Measured arrival", **args)

    def read(self, reference, expected_revision=None):
        return self.library.read_exact(self.character, reference, expected_sha=self.digest,
                                       expected_revision=expected_revision or self.revision)

    def test_candidates_exact_registration_and_read_without_copying_any_audio(self):
        details = self.library.candidates(self.character)
        self.assertEqual(details["takes"], [{
            "take_id": self.take, "sha256": self.digest, "samples": RATE, "scene": "Reference scene", "line_number": 1,
        }])
        self.assertNotIn("Private fixture wording", repr(details))
        self.assertFalse(self.profiles.root.exists())
        before = self.studio.scene(self.scene)
        record = self.register()
        self.assertEqual(self.register(), record)
        self.assertEqual(self.read(record["id"]), self.raw)
        self.assertEqual(self.library.list(self.character)["references"], [record])
        self.assertEqual(self.studio.scene(self.scene), before)
        with self.studio.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM take").fetchone()[0], 1)
            self.assertEqual({row["name"] for row in db.execute("PRAGMA table_info(signature_performance)")}, {
                "id", "character", "take_id", "label", "sha256", "revision", "samples",
            })
        self.assertFalse(self.profiles.root.exists())

    def test_explicit_review_digest_character_and_selected_source_are_required_before_writes(self):
        before = self.studio.db.read_bytes()
        for bad in ({"reviewed": False}, {"reviewed": 1}, {"expected_sha": "0" * 64},
                    {"expected_revision": "0" * 64}):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                self.register(**bad)
        self.assertEqual(self.studio.db.read_bytes(), before)
        other_revision = self.library.list("projector")["revision"]
        with self.assertRaisesRegex(Problem, "existing owner-imported"):
            self.library.register("projector", self.take, "Wrong speaker", expected_sha=self.digest,
                                  expected_revision=other_revision, reviewed=True)
        with self.studio.connect() as db:
            db.execute("UPDATE take SET source='Synthetic fixture' WHERE id=?", (self.take,))
        self.assertEqual(self.library.candidates(self.character)["takes"], [])
        with self.assertRaisesRegex(Problem, "existing owner-imported"):
            self.register()

    def test_reference_is_exact_even_when_a_different_source_is_selected(self):
        reference = self.register()
        other = self.studio.import_take(self.line, "Alternate selected words.", canonical_wav(b"\x20\x00" * RATE))
        self.assertNotEqual(other, self.take)
        self.assertEqual(self.read(reference["id"]), self.raw)
        with self.assertRaisesRegex(Problem, "existing owner-imported"):
            self.register()
        self.library.remove(self.character, reference["id"])
        self.assertEqual(self.studio.wav(self.take), self.raw)
        self.assertEqual(self.studio.scene(self.scene)["lines"][0]["active"], other)

    def test_content_and_cast_revision_changes_invalidate_old_reference_without_mutation(self):
        reference = self.register()
        self.profiles.update_settings(self.character, {"prompt": "Changed fixture persona."})
        current = self.library.list(self.character)
        self.assertNotEqual(current["revision"], self.revision)
        self.assertEqual(current["references"][0]["state"], "stale_revision")
        with self.assertRaisesRegex(Problem, "settings changed"):
            self.read(reference["id"])
        with self.assertRaisesRegex(Problem, "No matching"):
            self.read(reference["id"], current["revision"])
        with patch.dict(CAST[self.character], {"role": "Different fixture role"}):
            self.assertNotEqual(self.library.list(self.character)["revision"], current["revision"])
        self.assertEqual(self.studio.wav(self.take), self.raw)

    def test_original_audio_hash_drift_is_detected_even_if_metadata_looks_unchanged(self):
        reference = self.register()
        with self.studio.connect() as db:
            db.execute("UPDATE take SET wav=? WHERE id=?", (canonical_wav(b"\x02\x00" * RATE), self.take))
        with self.assertRaisesRegex(Problem, "exact recorded source changed"):
            self.read(reference["id"])
        other = self.library.list("mabel")
        self.assertEqual(other["references"], [])
        with self.assertRaisesRegex(Problem, "No matching"):
            self.library.read_exact("mabel", reference["id"], expected_sha=self.digest, expected_revision=other["revision"])
        with self.assertRaisesRegex(Problem, "no such"):
            self.library.remove("mabel", reference["id"])

    def test_refuses_unsafe_storage_or_public_worktree(self):
        self.root.chmod(0o750)
        try:
            with self.assertRaisesRegex(Problem, "owner-only"):
                self.library.list(self.character)
        finally:
            self.root.chmod(0o700)
        checkout = self.root / ".git"
        checkout.mkdir()
        (checkout / "HEAD").write_text("ref: refs/heads/main\n")
        with self.assertRaisesRegex(Problem, "outside Git"):
            self.register()

    def test_cli_listing_and_registration_only_modify_signature_metadata(self):
        command = [sys.executable, "-m", "cast_desk.signature_performance", "--data", str(self.root)]
        before = self.studio.db.read_bytes()
        candidate = subprocess.run(command + ["candidates", self.character],
                                   capture_output=True, text=True, timeout=8, check=True)
        self.assertEqual(json.loads(candidate.stdout)["takes"][0]["take_id"], self.take)
        self.assertEqual(self.studio.db.read_bytes(), before)
        selection = command + ["register", self.character, self.take, "Night scene",
                               "--sha256", self.digest, "--revision", self.revision]
        denied = subprocess.run(selection, capture_output=True, text=True, timeout=8)
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(self.studio.db.read_bytes(), before)
        saved = subprocess.run(selection + ["--reviewed"], capture_output=True, text=True, timeout=8, check=True)
        self.assertEqual(self.read(json.loads(saved.stdout)["id"]), self.raw)

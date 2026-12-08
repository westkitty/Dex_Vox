"""Versioned owner-authored cast settings; do not capture calls or voice settings."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cast_desk.profiles import MAX_CHARACTER_REVISIONS, ProfileStore
from cast_desk.studio import Problem


class CharacterRevisions(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.store = ProfileStore(self.path)

    def test_edit_preview_restore_preserves_privacy_and_unrelated_data(self):
        original = self.store.settings("codec")
        recap = self.store.save_recap("codec", "Not a revision", "Owner-only recap")
        settings = self.store.update_settings("codec", {
            "prompt": "An edited instruction.",
            "pronunciation": [{"text": "example", "spoken": "eg-zam-pull"}],
        })
        revision, = self.store.character_revisions("codec")
        self.assertEqual(set(revision), {"id", "saved_at"})
        self.assertRegex(revision["saved_at"], r"\+00:00$")
        old = self.store.preview_character_revision("codec", revision["id"])
        self.assertEqual(old["previous"], {key: original[key] for key in ("prompt", "pronunciation")})
        self.assertEqual(old["current"], {key: settings[key] for key in ("prompt", "pronunciation")})
        self.assertEqual(old["changed_fields"], ["prompt", "pronunciation"])
        self.assertEqual(len(old["expected_current"]), 64)
        self.store.update_settings("codec", {"no_history": True})
        self.assertEqual(self.store.character_revisions("codec"), [revision])
        restored = self.store.restore_character_revision("codec", revision["id"], old["expected_current"])
        self.assertEqual(restored, {**original, "no_history": True})
        self.assertEqual(self.store.recaps("codec"), [recap])
        newest, earlier = self.store.character_revisions("codec")
        self.assertEqual(earlier, revision)
        self.assertEqual(self.store.preview_character_revision("codec", newest["id"])["previous"], old["current"])

    def test_stale_and_cross_character_restores_do_not_mutate(self):
        self.store.update_settings("codec", {"prompt": "First fixture"})
        revision, = self.store.character_revisions("codec")
        preview = self.store.preview_character_revision("codec", revision["id"])
        self.store.update_settings("codec", {"prompt": "Second fixture"})
        with self.assertRaisesRegex(Problem, "preview again"):
            self.store.restore_character_revision("codec", revision["id"], preview["expected_current"])
        with self.assertRaisesRegex(Problem, "does not have"):
            self.store.preview_character_revision("mabel", revision["id"])
        self.assertEqual(self.store.settings("codec")["prompt"], "Second fixture")
        self.assertEqual(self.store.character_revisions("mabel"), [])

    def test_bound_no_op_and_owner_only_persistence(self):
        original = self.store.settings("codec")
        self.store.update_settings("codec", {"prompt": original["prompt"], "no_history": True})
        self.assertEqual(self.store.character_revisions("codec"), [])
        for i in range(MAX_CHARACTER_REVISIONS + 2):
            self.store.update_settings("codec", {"prompt": f"Fixture setting {i}"})
        reopened = ProfileStore(self.path)
        rows = reopened.character_revisions("codec")
        self.assertEqual(len(rows), MAX_CHARACTER_REVISIONS)
        self.assertEqual(reopened.preview_character_revision("codec", rows[0]["id"])["previous"]["prompt"],
                         f"Fixture setting {MAX_CHARACTER_REVISIONS}")
        self.assertEqual(len({row["id"] for row in rows}), MAX_CHARACTER_REVISIONS)
        self.assertEqual((self.path / "character-profiles" / "codec.json").stat().st_mode & 0o777, 0o600)
        self.assertTrue(reopened.delete("codec"))
        self.assertEqual(reopened.character_revisions("codec"), [])

    def test_size_rejects_unrecordable_edit_without_silent_recap_loss(self):
        base = self.store.settings("codec")["prompt"]
        self.store.save_recap("codec", "Private note", "Retained")
        before = self.store.export("codec")
        with patch("cast_desk.profiles.MAX_PROFILE_BYTES", 1800):
            with self.assertRaisesRegex(Problem, "exceeds the storage limit"):
                self.store.update_settings("codec", {"prompt": "é" * 1400})
        self.assertEqual(self.store.export("codec"), before)
        self.assertEqual(self.store.settings("codec")["prompt"], base)

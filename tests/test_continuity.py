import tempfile
import unittest
from pathlib import Path

from cast_desk.profiles import MAX_RECAP_REVISIONS, ProfileStore
from cast_desk.studio import Problem


class ContinuityRevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = ProfileStore(self.root)

    def test_old_rows_load_and_restore_after_restart(self):
        recap = self.store.save_recap("codec", "Station", "Before.")
        self.assertNotIn("revisions", recap)
        changed = self.store.save_recap("codec", "Station edited", "After.", recap["id"])
        saved = changed["revisions"][0]
        self.assertEqual(saved["text"], "Before.")
        self.assertEqual(self.store.save_recap("codec", "Station edited", "After.", recap["id"]), changed)
        self.store = ProfileStore(self.root)
        restored = self.store.restore_recap("codec", recap["id"], saved["id"])
        self.assertEqual((restored["name"], restored["text"]), ("Station", "Before."))
        self.assertEqual(restored["revisions"][0]["text"], "After.")
        self.assertEqual(self.store.continuity("codec", None), "")
        self.assertEqual(self.store.continuity("codec", recap["id"]), "Before.")

    def test_revision_bound_conflict_and_privacy(self):
        recap = self.store.save_recap("codec", "Station", "Before.")
        rid = recap["id"]
        edited = self.store.save_recap("codec", "New name", "Edited.", rid)
        revision = edited["revisions"][0]["id"]
        self.store.save_recap("codec", "Station", "Another recap using original name.")
        with self.assertRaisesRegex(Problem, "now uses that name"):
            self.store.restore_recap("codec", rid, revision)
        with self.assertRaises(Problem):
            self.store.restore_recap("mabel", rid, revision)
        for i in range(6):
            edited = self.store.save_recap("codec", "New name", f"Note {i}.", rid)
        self.assertEqual(len(edited["revisions"]), MAX_RECAP_REVISIONS)
        self.store.update_settings("codec", {"no_history": True})
        self.assertEqual(self.store.continuity("codec", rid), "")
        with self.assertRaisesRegex(Problem, "Turn off no-history"):
            self.store.restore_recap("codec", rid, edited["revisions"][0]["id"])
        self.assertTrue(self.store.delete("codec"))
        self.assertFalse((Path(self.root) / "character-profiles/codec.json").exists())

import tempfile
import unittest
from cast_desk.studio import Studio, Problem, canonical_wav


class SceneEditTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s = Studio(folder.name)
        self.sid = self.s.add_scene("Edit fixture")["id"]
        self.one = self.s.add_line(self.sid, "dexgpt", "One.", 125)["lines"][0]["id"]
        self.two = self.s.add_line(self.sid, "codec", "Two.", 0)["lines"][1]["id"]
        self.wav = canonical_wav(b"\x01\x01" * 2400)
        self.take = self.s.import_take(self.one, "One.", self.wav)
        self.s.import_take(self.two, "Two.", self.wav)

    def read(self):
        return self.s.scene(self.sid)

    def edit(self, operation, lid=None, **params):
        return self.s.edit_scene(self.sid, self.read()["edit_revision"], operation, lid, **params)

    def test_reorder_and_undo_after_restart(self):
        before = self.read()
        after = self.edit("down", self.one)
        self.assertEqual([r["id"] for r in after["lines"]], [self.two, self.one])
        self.assertEqual(after["timing"]["cues"][1]["start_sample"], 2400)
        with self.assertRaisesRegex(Problem, "Refresh"):
            self.s.export(self.sid, before["timing"]["revision"])
        self.s = Studio(self.s.root)
        self.assertEqual(self.edit("undo")["timing"], before["timing"])

    def test_remove_keeps_audio_and_undo_restores_it(self):
        before = self.read()["timing"]
        self.assertEqual(len(self.edit("remove", self.one)["lines"]), 1)
        self.assertEqual(self.s.wav(self.take), self.wav)
        with self.assertRaisesRegex(Problem, "Line not found"):
            self.s.import_take(self.one, "No.", self.wav)
        self.assertEqual(self.edit("undo")["timing"], before)

    def test_duplicate_is_unrecorded_and_revision_keeps_take(self):
        duplicate = self.edit("duplicate", self.one)
        lines = duplicate["lines"]
        self.assertEqual([r["text"] for r in lines], ["One.", "One.", "Two."])
        self.assertEqual(lines[1]["takes"], [])
        self.assertFalse(duplicate["timing"]["complete"])
        self.edit("undo")
        revised = self.edit("revise", self.one, text="New.", gap=0)
        self.assertEqual(revised["lines"][0]["text"], "New.")
        self.assertFalse(revised["lines"][0]["ready"])
        self.assertEqual(revised["lines"][0]["takes"][0]["id"], self.take)
        self.assertEqual(self.s.wav(self.take), self.wav)
        self.assertEqual(self.edit("undo")["lines"][0]["active"], self.take)

    def test_reject_stale_edit_undo_and_pending_render(self):
        old = self.read()["edit_revision"]
        self.edit("down", self.one)
        with self.assertRaisesRegex(Problem, "Refresh"):
            self.s.edit_scene(self.sid, old, "remove", self.one)
        self.s.import_take(self.one, "New take.", self.wav)
        self.assertFalse(self.read()["can_undo"])
        with self.assertRaisesRegex(Problem, "Nothing to undo"):
            self.edit("undo")
        with self.s.connect() as c:
            c.execute("INSERT INTO job VALUES(?,?,?,?,?,'queued',NULL,NULL)",
                      ("edit-running", self.one, "dexgpt", "New take.", self.take))
        with self.assertRaisesRegex(Problem, "render"):
            self.edit("remove", self.one)
        self.assertEqual(len(self.read()["lines"]), 2)

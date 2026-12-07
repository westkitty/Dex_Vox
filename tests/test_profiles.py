import os
import pathlib
import tempfile
import unittest

from cast_desk.profiles import ProfileStore, pronunciations_for
from cast_desk.studio import CAST, Problem


class CharacterProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ProfileStore(self.tmp.name)

    def test_pronunciation_non_cascading_and_only_tts_copy(self):
        rules = [
            {"text": "Jay’zen", "spoken": "Jay zen"},
            {"text": "NiAlBu", "spoken": "nee-al-boo"},
            {"text": "Jay zen", "spoken": "unwanted cascade"},
            {"text": "Jay’zen Prime", "spoken": "Prime"},
        ]
        source = "JAY'ZEN met NiAlBu and Jay’zen Prime, not xNiAlBu or NiAlBu2."
        self.assertEqual(pronunciations_for(source, rules),
                         "Jay zen met nee-al-boo and Prime, not xNiAlBu or NiAlBu2.")
        self.assertEqual(source, "JAY'ZEN met NiAlBu and Jay’zen Prime, not xNiAlBu or NiAlBu2.")
        self.assertEqual(pronunciations_for(source, []), source)

    def test_pronunciation_rejects_ambiguous_apostrophes_and_newlines(self):
        for inputs in [
            [{"text": "Jay’zen", "spoken": "A"}, {"text": "jay'zen", "spoken": "B"}],
            [{"text": "NiAlBu", "spoken": "nee\nal"}],
        ]:
            with self.assertRaises(Problem):
                self.store.update_settings("codec", {"pronunciation": inputs})
        self.assertEqual(self.store.settings("codec")["pronunciation"], [])

    def test_character_settings_isolated_and_cannot_change_manual_binding(self):
        self.store.update_settings("codec", {"prompt": "Be exact.", "no_history": True})
        restarted = ProfileStore(self.tmp.name)
        self.assertEqual(restarted.settings("codec")["prompt"], "Be exact.")
        self.assertTrue(restarted.settings("codec")["no_history"])
        self.assertEqual(restarted.settings("codec")["voice_slot"], "codec")
        self.assertEqual(restarted.settings("dexgpt")["prompt"], CAST["dexgpt"]["persona"])
        for edit in ({"voice_slot": "dexgpt"}, {"no_history": "false"}):
            with self.assertRaises(Problem):
                restarted.update_settings("codec", edit)
        with self.assertRaises(Problem):
            restarted.export("../codec")

    def test_recaps_are_explicit_editable_and_isolated(self):
        row = self.store.save_recap("codec", "Archive room", "The list is incomplete.")
        self.assertEqual(self.store.continuity("codec", None), "")
        self.assertEqual(self.store.continuity("codec", row["id"]), row["text"])
        with self.assertRaises(Problem):
            self.store.continuity("mabel", row["id"])
        with self.assertRaises(Problem):
            self.store.save_recap("mabel", "Trick", "Different character.", row["id"])
        self.assertFalse(self.store.remove_recap("mabel", row["id"]))
        with self.assertRaises(Problem):
            self.store.save_recap("codec", "archive room", "Duplicate names confuse selection.")
        updated = self.store.save_recap("codec", "At the desk", "Found the missing page.", row["id"])
        self.assertEqual(updated["id"], row["id"])
        self.assertEqual(self.store.recaps("codec"), [updated])
        self.assertTrue(self.store.remove_recap("codec", row["id"]))

    def test_no_history_disables_recall_and_persistence_but_allows_owner_export_and_delete(self):
        row = self.store.save_recap("codec", "Archive room", "The list is incomplete.")
        other = self.store.save_recap("mabel", "Station", "Keep this.")
        self.store.update_settings("codec", {"no_history": True})
        self.assertEqual(self.store.continuity("codec", row["id"]), "")
        with self.assertRaises(Problem):
            self.store.save_recap("codec", "Another", "This must not persist.")
        archive = self.store.export("codec")
        self.assertEqual(archive["recaps"], [row])
        self.assertEqual(set(archive), {"version", "character", "settings", "recaps"})
        path = pathlib.Path(self.tmp.name) / "character-profiles" / "codec.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertTrue(self.store.delete("codec"))
        self.assertFalse(path.exists())
        self.assertEqual(self.store.recaps("mabel"), [other])
        self.assertEqual(self.store.recaps("codec"), [])

    def test_link_not_followed_and_corruption_not_overwritten(self):
        private = pathlib.Path(self.tmp.name)
        victim = private / "different-purpose.txt"
        victim.write_text("not a character profile")
        self.store.settings("codec")
        path = private / "character-profiles" / "codec.json"
        path.symlink_to(victim)
        with self.assertRaises(Problem):
            self.store.update_settings("codec", {"prompt": "No."})
        self.assertTrue(path.is_symlink())
        self.assertEqual(victim.read_text(), "not a character profile")
        self.store.delete("codec")
        self.assertTrue(victim.exists())
        path.write_text("bad data")
        os.chmod(path, 0o600)
        with self.assertRaises(Problem):
            self.store.update_settings("codec", {"prompt": "No."})
        self.assertEqual(path.read_text(), "bad data")


if __name__ == "__main__":
    unittest.main()

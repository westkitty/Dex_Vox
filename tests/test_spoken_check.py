import hashlib
import tempfile
import unittest

from cast_desk.spoken_check import check_selected_take, compare
from cast_desk.studio import Problem, RATE, Studio, canonical_wav


class WordComparisonTest(unittest.TestCase):
    def test_normalized_match_keeps_original_text_for_review(self):
        script = "JAY’ZEN, Café — don’t stop!"
        heard = "jay'zen cafe\u0301. DON'T stop."
        result = compare(script, heard)
        self.assertEqual(result["status"], "no_differences")
        self.assertEqual((result["script_text"], result["heard_text"]), (script, heard))
        self.assertEqual(result["changes"], [])
        self.assertIs(result["human_review"], True)

    def test_exact_pause_markers_are_not_spoken_words(self):
        words = "Listen (pause) now. [ PAUSE ] Stay here."
        report = compare(words, "Listen now. Stay here.")
        self.assertEqual(report["status"], "no_differences")
        self.assertEqual(report["pause_markers"], 2)
        self.assertEqual(report["script_text"], words)

    def test_pause_cues_do_not_hide_other_words_or_negation(self):
        report = compare("Pause (here) and wait. (Pause) He has not been informed.",
                         "Pause and wait. He has been informed.")
        self.assertEqual(report["pause_markers"], 1)
        self.assertEqual([c["script"] for c in report["changes"]], [["here"], ["not"]])
        self.assertEqual(report["counts"]["omission"], 2)
        self.assertEqual(compare("Pause here.", "Pause here.")["pause_markers"], 0)
        self.assertEqual(compare("Speak (pause 2 seconds) now.", "Speak now.")["counts"]["omission"], 3)
        self.assertEqual(compare("Listen (pause).", "Listen pause.")["counts"]["addition"], 1)
        with self.assertRaisesRegex(Problem, "no words"):
            compare("[Pause]", "nothing")

    def test_expected_omission_repeat_addition_and_substitution(self):
        scenarios = [
            ("Please take the quiet route home", "Please take the route home", "omission", ["quiet"], []),
            ("Take the quiet route home", "Take the quiet route quiet route home", "repeat", [], ["quiet", "route"]),
            ("Stay here", "Stay here here", "repeat", [], ["here"]),
            ("Keep the door open", "Keep the heavy door open", "addition", [], ["heavy"]),
            ("Turn toward daylight", "Turn toward midnight", "substitution", ["daylight"], ["midnight"]),
        ]
        for script, heard, kind, left, right in scenarios:
            with self.subTest(kind=kind, script=script):
                result = compare(script, heard)
                self.assertEqual(result["status"], "review")
                self.assertIs(result["human_review"], True)
                self.assertEqual(len(result["changes"]), 1)
                self.assertEqual(result["counts"][kind], max(len(left), len(right)))
                row = result["changes"][0]
                self.assertEqual((row["kind"], row["script"], row["heard"]), (kind, left, right))

    def test_mixed_edits_are_ordered_and_deterministic(self):
        args = ("Now open the shutter and watch the tide come in.",
                "Please open the shutter and watch the tide tide come in twice.")
        result = compare(*args)
        self.assertEqual(result, compare(*args))
        self.assertEqual([x["kind"] for x in result["changes"]], ["substitution", "repeat", "addition"])
        self.assertEqual([x["heard_start"] for x in result["changes"]], [0, 8, 11])

    def test_no_speech_not_inferred_to_be_mass_omission(self):
        result = compare("Listen.", "  …  ")
        self.assertEqual(result["status"], "inconclusive")
        self.assertEqual(result["changes"], [])
        self.assertIs(result["human_review"], True)

    def test_limits_fail_instead_of_truncating_words(self):
        for script, heard in ((5, ""), ("a" * 701, "a"), ("a " * 257, "a"), ("a", "a " * 257), ("a", "x" * 4001)):
            with self.subTest(script=str(script)[:7], heard=str(heard)[:7]):
                with self.assertRaises(Problem):
                    compare(script, heard)


class SelectedTakeCheckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.studio = Studio(folder.name)
        self.sid = self.studio.add_scene("Fixture for wording review")["id"]
        self.lid = self.studio.add_line(self.sid, "projector", "The original caption.", 0)["lines"][0]["id"]
        self.raw = canonical_wav(b"\x01\x00" * RATE)
        self.tid = self.studio.import_take(self.lid, "The original caption.", self.raw)
        self.rev = self.studio.scene(self.sid)["edit_revision"]
        self.sha = hashlib.sha256(self.raw).hexdigest()

    def test_check_uses_exact_selected_wav_and_script_read_only(self):
        scene_before = self.studio.scene(self.sid)
        before = self.studio.db.read_bytes()
        calls = []

        def transcribe(raw):
            calls.append(raw)
            return "The original caption caption."

        result = check_selected_take(self.studio, self.sid, self.lid, self.tid, self.sha,
                                     scene_before["edit_revision"], transcribe)
        self.assertEqual(result["script_text"], "The original caption.")
        self.assertEqual(result["take_id"], self.tid)
        self.assertEqual(result["sha256"], self.sha)
        self.assertEqual(result["changes"][0]["kind"], "repeat")
        self.assertEqual(calls, [self.raw])
        self.assertEqual(self.studio.db.read_bytes(), before)
        self.assertEqual(self.studio.scene(self.sid), scene_before)

    def test_stale_or_tampered_input_does_not_call_asr(self):
        def forbidden(_raw):
            self.fail("invalid selection reached ASR")
        for tid, sha, rev in ((self.tid, "0" * 64, self.rev), ("other", self.sha, self.rev),
                              (self.tid, self.sha, "0" * 64)):
            with self.assertRaisesRegex(Problem, "[Rr]efresh"):
                check_selected_take(self.studio, self.sid, self.lid, tid, sha, rev, forbidden)
        with self.studio.connect() as con:
            con.execute("UPDATE take SET wav=? WHERE id=?", (canonical_wav(b"\x02\x00" * RATE), self.tid))
        with self.assertRaisesRegex(Problem, "[Rr]efresh"):
            check_selected_take(self.studio, self.sid, self.lid, self.tid, self.sha, self.rev, forbidden)

    def test_out_of_range_take_not_sent_or_truncated(self):
        for samples in (RATE // 10 - 1, RATE * 20 + 1):
            with self.subTest(samples=samples):
                raw = canonical_wav(b"\x01\x00" * samples)
                tid = self.studio.import_take(self.lid, "The selected caption.", raw)
                with self.assertRaisesRegex(Problem, "20 seconds"):
                    check_selected_take(self.studio, self.sid, self.lid, tid, hashlib.sha256(raw).hexdigest(),
                                        self.studio.scene(self.sid)["edit_revision"],
                                        lambda _raw: self.fail("out-of-range take reached ASR"))

    def test_selection_changed_during_asr_returns_no_stale_result(self):
        def transcribe(_raw):
            self.studio.import_take(self.lid, "A new take.", self.raw)
            return "The original caption."
        with self.assertRaisesRegex(Problem, "[Rr]efresh"):
            check_selected_take(self.studio, self.sid, self.lid, self.tid, self.sha, self.rev, transcribe)

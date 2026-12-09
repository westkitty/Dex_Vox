"""Review tickets are local, bounded, short lived and never approve a voice."""
import base64
import tempfile
import unittest
from unittest.mock import patch

from cast_desk.signature_performance import SignatureLibrary
from cast_desk.signature_review import SignatureReview, TICKET_SECONDS
from cast_desk.studio import Problem, RATE, Studio, canonical_wav


class SignatureReviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.studio = Studio(folder.name)
        self.audio = canonical_wav(b"\x12\x00" * RATE)
        scene = self.studio.add_scene("Review fixture")["id"]
        line = self.studio.add_line(scene, "codec", "Fixture sample.", 0)["lines"][0]["id"]
        self.studio.import_take(line, "Fixture sample.", self.audio)
        self.library = SignatureLibrary(self.studio.root)
        self.review = SignatureReview(self.library)
        data = self.review.routes("list", {"character": "codec"})
        row, = data["takes"]
        self.pins = {"character": "codec", "take_id": row["take_id"],
                     "sha256": row["sha256"], "revision": data["revision"]}

    def test_exact_playback_then_review_and_save_one_time(self):
        with patch("cast_desk.signature_review.monotonic", return_value=100) as clock:
            preview = self.review.routes("preview", self.pins)
            self.assertEqual(base64.b64decode(preview["wav"]), self.audio)
            ticket = preview["ticket"]
            save = {**self.pins, "ticket": ticket, "label": "Quiet certainty", "reviewed": True}
            with self.assertRaisesRegex(Problem, "Finish playing"):
                self.review.routes("save", save)
            with self.assertRaisesRegex(Problem, "Finish playing"):
                self.review.routes("ended", {"ticket": ticket})
            clock.return_value = 101
            self.assertTrue(self.review.routes("ended", {"ticket": ticket})["ready"])
            with self.assertRaisesRegex(Problem, "Confirm"):
                self.review.routes("save", {**save, "reviewed": False})
            with self.assertRaisesRegex(Problem, "expired or changed"):
                self.review.routes("save", {**save, "sha256": "0" * 64})
            saved = self.review.routes("save", save)
            with self.assertRaisesRegex(Problem, "expired or changed"):
                self.review.routes("save", save)
            self.assertEqual(self.review.routes("list", {"character": "codec"})["references"], [saved])
            replay = self.review.routes("play", {"character": "codec", "reference": saved["id"],
                                                "sha256": self.pins["sha256"], "revision": self.pins["revision"]})
            self.assertEqual(base64.b64decode(replay["wav"]), self.audio)

    def test_cancelled_expired_or_changed_references_cannot_be_saved(self):
        with patch("cast_desk.signature_review.monotonic", return_value=100) as clock:
            first = self.review.routes("preview", self.pins)["ticket"]
            self.review.routes("cancel", {"ticket": first})
            with self.assertRaisesRegex(Problem, "expired"):
                self.review.routes("ended", {"ticket": first})
            second = self.review.routes("preview", self.pins)["ticket"]
            clock.return_value += TICKET_SECONDS
            with self.assertRaisesRegex(Problem, "expired"):
                self.review.routes("ended", {"ticket": second})
            third = self.review.routes("preview", self.pins)["ticket"]
            clock.return_value += 1
            self.review.routes("ended", {"ticket": third})
            self.library.profiles.update_settings("codec", {"prompt": "Edited character fixture."})
            with self.assertRaisesRegex(Problem, "settings changed"):
                self.review.routes("save", {**self.pins, "ticket": third, "reviewed": True, "label": "Stale"})
            self.assertEqual(self.review.routes("list", {"character": "codec"})["references"], [])

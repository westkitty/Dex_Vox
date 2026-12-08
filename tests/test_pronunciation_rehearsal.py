import hashlib
import tempfile
import unittest

from cast_desk.profiles import pronunciations_for
from cast_desk.shelf import REHEARSAL_WAV_LIMIT, Shelf
from cast_desk.studio import Problem, Studio, canonical_wav
from test_voice_shelf import DexFixture


class RehearsalFixture(DexFixture):
    def __init__(self):
        super().__init__()
        self.payloads = []
        self.reassign_during_read = None

    def __call__(self, path, body=None, binary=False):
        if path == "/api/voice/render":
            self.payloads.append(body)
        if path == "/api/media/exact.wav/download" and self.reassign_during_read:
            self.reassign_during_read()
        return super().__call__(path, body, binary)


class PronunciationRehearsalTest(unittest.TestCase):
    rules = [
        {"text": "Jay'zen", "spoken": "jay zen"},
        {"text": "NiAlBu", "spoken": "nee al boo"},
        {"text": "jay zen", "spoken": "not a cascading replacement"},
    ]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fixture = RehearsalFixture()
        self.studio = Studio(self.temp.name, renderer=self.no_fallback)
        self.shelf = Shelf(self.studio, 31337, request=self.fixture)
        self.studio.shelf = self.shelf

    def no_fallback(self, *args):
        self.fail("Rehearsal must never use the studio fallback renderer")

    def bind(self):
        self.shelf.bind_tiger("ready-voice", "a" * 16, reviewed=True)

    def test_receipt_matches_live_substitution_does_not_save_dex_vox_take(self):
        self.bind()
        before = self.shelf.binding("tiger")
        text = "  Jay’zen saw NiAlBu; NiAlBux stayed.  "
        result = self.shelf.rehearse_pronunciation("tiger", text, self.rules)
        self.assertEqual(result["written"], text)
        self.assertEqual(result["spoken"], pronunciations_for(text.strip(), self.rules))
        self.assertEqual(result["spoken"], "jay zen saw nee al boo; NiAlBux stayed.")
        self.assertEqual(result["voice"], "Ready Voice")
        self.assertEqual(result["wav"], self.fixture.voice)
        self.assertEqual(self.fixture.payloads, [{
            "profile_id": "ready-voice", "engine": before["engine"],
            "text": result["spoken"], "save_prompts": False,
        }])
        self.assertEqual(self.shelf.binding("tiger"), before)
        self.assertIsNone(self.shelf.audio(self.fixture.digest))
        with self.studio.connect() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM talk").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM shelf_ops").fetchone()[0], 0)

    def test_refuses_no_review_stale_or_unapproved_before_starting_render(self):
        with self.assertRaisesRegex(Problem, "approved by ear"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)
        self.bind()
        profile = self.fixture.profiles["ready-voice"]
        profile["fingerprint"] = "f" * 16
        with self.assertRaisesRegex(Problem, "changed or is not ready"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)
        profile["fingerprint"] = "a" * 16
        profile["approval"]["state"] = "draft"
        with self.assertRaisesRegex(Problem, "approved DexDiffusion voice"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)
        self.assertEqual(self.fixture.payloads, [])

    def test_rejects_oversized_but_valid_wav_before_return(self):
        self.bind()
        self.fixture.voice = canonical_wav(b"\x01\x03" * (REHEARSAL_WAV_LIMIT // 2))
        self.fixture.digest = hashlib.sha256(self.fixture.voice).hexdigest()
        with self.assertRaisesRegex(Problem, "exceeds 4 MiB"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)

    def test_rejects_audio_for_a_changed_binding_or_digest(self):
        self.bind()
        self.fixture.stale = True
        with self.assertRaisesRegex(Problem, "checksum mismatch"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)
        self.fixture.stale = False

        def reassign():
            with self.studio.connect() as connection:
                connection.execute("UPDATE shelf_binding SET reviewed=0 WHERE speaker='tiger'")

        self.fixture.reassign_during_read = reassign
        with self.assertRaisesRegex(Problem, "changed during rehearsal"):
            self.shelf.rehearse_pronunciation("tiger", "Jay’zen", self.rules)

    def test_short_single_line_and_expansion_bounds(self):
        self.bind()
        for invalid in ("x" * 241, "One\nTwo", "Invalid\ud800", ""):
            with self.subTest(invalid=invalid), self.assertRaises(Problem):
                self.shelf.rehearse_pronunciation("tiger", invalid, self.rules)
        with self.assertRaisesRegex(Problem, "exceeds 360"):
            self.shelf.rehearse_pronunciation("tiger", "a " * 8, [{"text": "a", "spoken": "b" * 60}])
        self.assertEqual(self.fixture.payloads, [])

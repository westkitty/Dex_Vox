"""Owner-directed passage persistence and shared admission coverage."""
import tempfile
import time
import unittest

from unittest.mock import Mock

from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.profiles import ProfileStore
from cast_desk.studio import Problem
from test_live_conversation import Backend, PCM


class ScriptCheckAdmission(unittest.TestCase):
    def test_script_check_uses_same_slot_without_changing_release_contract(self):
        backend = LiveBackend(Mock(), "fixture", object())
        backend.ollama = Mock(side_effect=lambda path,*_: {"models":[{"name":"fixture","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]})
        desk = LiveDesk(backend, synthetic=True)
        self.addCleanup(desk.shutdown)
        with desk.pronunciation_slot(kind="script check"):
            self.assertEqual(desk.release_occupancy(), {
                "open_sessions": 0, "model_preparations": 0, "pronunciation_rehearsals": 1,
            })
            with self.assertRaisesRegex(Problem, "voice or wording check"):
                desk.start("codec", text_only=True)
            with self.assertRaisesRegex(Problem, "voice or wording check"):
                desk.prepare_model()
            with self.assertRaisesRegex(Problem, "voice or wording check"):
                with desk.pronunciation_slot():
                    self.fail("pronunciation must not overlap a script check")
        self.assertEqual(desk.release_occupancy()["pronunciation_rehearsals"], 0)


class ConversationBookmarks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profiles = ProfileStore(folder.name)
        self.backend = Backend()
        self.desk = LiveDesk(self.backend, self.profiles, synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def session(self, character="codec", **settings):
        sid = self.desk.start(character, **settings)["session"]
        self.addCleanup(self.desk.close, sid)
        return sid, self.desk.get(sid)

    def voice(self, session):
        number = session.submit(PCM)["turn"]
        session.future.result(2)
        drained = next(e for e in session.poll(0, 0)["events"] if e["type"] == "drained")
        return number, drained["samples"]

    def text(self, session, words, *, deliver=True):
        number = session.submit_text(words)["turn"]
        session.future.result(2)
        if deliver:
            event = next(e for e in session.poll(0, 0)["events"] if e["type"] == "transcript")
            self.assertEqual(event["turn"], number)
        return number

    def test_voice_passage_requires_exact_ack_and_explicit_save(self):
        token, session = self.session()
        turn, samples = self.voice(session)
        self.assertEqual(self.profiles.bookmarks("codec"), [])
        self.assertFalse(session.ack(turn, samples - 1)["heard"])
        with self.assertRaisesRegex(Problem, "acknowledged"):
            session.save_bookmark(self.profiles, "Named witness", turn)
        self.assertTrue(session.ack(turn, samples)["heard"])
        self.assertEqual(self.profiles.bookmarks("codec"), [])
        saved = session.save_bookmark(self.profiles, "Named witness", turn)
        self.assertEqual(saved["input"], "Synthetic witness phrase.")
        self.assertEqual(saved["reply"], "The first reply was delivered. The second reply was delivered.")
        self.assertEqual(set(saved), {"id", "name", "input", "reply"})
        self.assertEqual(self.profiles.export("codec")["bookmarks"], [saved])
        self.desk.close(token)
        with self.assertRaisesRegex(Problem, "expired"):
            session.save_bookmark(self.profiles, "Closed", turn)

    def test_text_requires_delivery_and_retains_only_most_recent_passage(self):
        _, session = self.session(text_only=True)
        first = self.text(session, "First fixture text.", deliver=False)
        with self.assertRaisesRegex(Problem, "acknowledged"):
            session.save_bookmark(self.profiles, "Never displayed", first)
        session.poll(0, 0)
        # Use a deterministic old turn timestamp rather than sleeping.
        session.last_turn_mono = time.monotonic() - 1
        second = self.text(session, "Second fixture text.")
        with self.assertRaisesRegex(Problem, "acknowledged"):
            session.save_bookmark(self.profiles, "No longer most recent", first)
        self.assertEqual(session.save_bookmark(self.profiles, "Visible", second)["input"], "Second fixture text.")

    def test_private_sessions_cannot_save_in_either_mode(self):
        _, voice = self.session(no_history=True)
        _, typed = self.session(no_history=True, text_only=True)
        turn, samples = self.voice(voice)
        self.assertTrue(voice.ack(turn, samples)["heard"])
        for session, current in [(voice, turn), (typed, self.text(typed, "Not for saving."))]:
            with self.assertRaisesRegex(Problem, "no-history"):
                session.save_bookmark(self.profiles, "Keep private", current)
        self.assertEqual(self.profiles.bookmarks("codec"), [])
        self.assertNotIn("bookmarks", self.profiles.export("codec"))

    def test_character_scope_session_scope_and_delete(self):
        _, codec = self.session(text_only=True)
        _, mabel = self.session("mabel", text_only=True)
        _, other_codec = self.session(text_only=True)
        turn = self.text(codec, "Only this session heard this.")
        with self.assertRaisesRegex(Problem, "acknowledged"):
            other_codec.save_bookmark(self.profiles, "Other session", turn)
        saved = codec.save_bookmark(self.profiles, "Original", turn)
        self.assertFalse(self.profiles.remove_bookmark("mabel", saved["id"]))
        self.assertEqual(self.profiles.bookmarks("mabel"), [])
        next_turn = self.text(mabel, "Other cast member.")
        other = mabel.save_bookmark(self.profiles, "Original", next_turn)
        self.assertNotEqual(saved["id"], other["id"])
        self.profiles.update_settings("codec", {"no_history": True})
        self.assertEqual(self.profiles.bookmarks("codec"), [])
        with self.assertRaisesRegex(Problem, "no-history"):
            codec.save_bookmark(self.profiles, "Profile changed", turn)
        self.assertTrue(self.profiles.remove_bookmark("codec", saved["id"]))
        self.assertEqual(self.profiles.bookmarks("mabel"), [other])
        self.assertNotIn("bookmarks", self.profiles.export("codec"))

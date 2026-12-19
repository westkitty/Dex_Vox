"""Per-character response policies keep identities, privacy and accepted playback intact."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cast_desk.live import LiveDesk
from cast_desk.profiles import ProfileStore
from cast_desk.studio import CAST, Problem
from test_live_conversation import Backend


LONG_PART = "A full sentence with a recognizable ending. "


class LongReplyBackend(Backend):
    def __init__(self):
        super().__init__()
        self.parts = 0
        self.voices = []
        self.sequence = None

    def generate(self, messages, stop):
        self.inputs.append(messages)
        if self.sequence is not None:
            yield from self.sequence
            return
        for _ in range(40):
            self.parts += 1
            yield LONG_PART

    def say(self, character, text, stop):
        self.voices.append((character, text))
        return super().say(character, text, stop)


class CharacterResponsePolicy(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = ProfileStore(self.root)
        self.backend = LongReplyBackend()
        self.desk = LiveDesk(self.backend, self.store, synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def open_session(self, character="codec", **settings):
        result = self.desk.start(character, **settings)
        self.addCleanup(self.desk.close, result["session"])
        return self.desk.get(result["session"])

    def reply(self, session, kind):
        turn = session.submit_text("Fixture question.")["turn"]
        session.future.result(3)
        event = next(e for e in session.poll(0, 0)["events"] if e["type"] == kind)
        self.assertEqual(event["turn"], turn)
        return event

    def test_legacy_profile_default_and_validation(self):
        self.store.update_settings("codec", {"prompt": "Existing prompt."})
        f = self.root / "character-profiles" / "codec.json"
        legacy = json.loads(f.read_text())
        del legacy["settings"]["response_policy"]
        f.write_text(json.dumps(legacy))
        self.assertEqual(self.store.settings("codec")["response_policy"], "standard")
        for bad in ("", "strange", 42, None, ["brief"], {"brief": True}):
            with self.assertRaisesRegex(Problem, "standard, brief, or deliberate"):
                self.store.update_settings("codec", {"response_policy": bad})
        self.assertEqual(self.store.settings("codec")["prompt"], "Existing prompt.")
        self.assertNotIn("response_policy", json.loads(f.read_text())["settings"])

    def test_different_text_policies_and_live_session_snapshot(self):
        existing = self.open_session(text_only=True)
        self.store.update_settings("codec", {"response_policy": "brief"})
        brief = self.open_session(text_only=True, no_history=True)
        self.assertTrue(brief.no_history)
        short = self.reply(brief, "transcript")["reply"]
        self.assertLessEqual(len(short), 650)
        self.assertTrue(short.endswith("…"))
        self.assertLess(self.backend.parts, 40)
        self.assertIn(CAST["codec"]["persona"], self.backend.inputs[-1][0]["content"])
        self.assertIn("Do not steer into a new topic", self.backend.inputs[-1][0]["content"])
        self.assertFalse(brief.heard)
        self.assertEqual(self.reply(existing, "transcript")["reply"], (LONG_PART * 40).strip())
        self.assertEqual(self.backend.inputs[-1][0]["content"],
                         CAST["codec"]["persona"] + " This is a text chat. Reply directly and concisely.")
        self.assertEqual(self.store.settings("mabel")["response_policy"], "standard")

    def test_deliberate_text_and_voice_have_bounded_but_distinct_rendering(self):
        self.store.update_settings("codec", {"response_policy": "deliberate"})
        typed = self.open_session(text_only=True)
        measured = self.reply(typed, "transcript")["reply"]
        self.assertLessEqual(len(measured), 1600)
        self.assertGreater(len(measured), 650)
        self.assertTrue(measured.endswith("…"))
        self.assertIn("at most one useful follow-up", self.backend.inputs[-1][0]["content"])
        deliberate = self.open_session()
        event = self.reply(deliberate, "drained")
        self.assertEqual(event["samples"], 96000)
        self.assertEqual([speaker for speaker, _ in self.backend.voices], ["codec"] * 4)
        self.assertTrue(deliberate.ack(event["turn"], event["samples"])["heard"])
        self.store.update_settings("codec", {"response_policy": "brief"})
        brief = self.open_session()
        event = self.reply(brief, "drained")
        self.assertEqual(event["samples"], 48000)
        self.assertEqual([speaker for speaker, _ in self.backend.voices[-2:]], ["codec"] * 2)

    def test_exact_bound_keeps_complete_reply_when_transport_adds_whitespace(self):
        self.store.update_settings("codec", {"response_policy": "brief"})
        body = "x" * 649 + "."
        for parts in (["  " + body + "\n"], [body[:300], body[300:], " ", "\n"]):
            with self.subTest(parts=len(parts)):
                self.backend.sequence = parts
                session = self.open_session(text_only=True, no_history=True)
                self.assertEqual(self.reply(session, "transcript")["reply"], body)

    def test_standard_counts_visible_text_not_provider_padding(self):
        body = "x" * 2999 + "."
        for chunks in (["   " + body + "  "], [" ", "  ", body[:17], body[17:], "\n", "\t"],
                       [body[:2999], ". ", "  "]):
            with self.subTest(chunks=len(chunks)):
                self.backend.sequence = chunks
                session = self.open_session(text_only=True, no_history=True)
                self.assertEqual(self.reply(session, "transcript")["reply"], body)
                self.assertFalse(session.heard)

    def test_standard_marks_only_real_truncation(self):
        body = "x" * 2999 + "."
        for chunks in ([body + " more"], [body, " ", " more"], [" ", body+" ", "more"]):
            with self.subTest(chunks=len(chunks)):
                self.backend.sequence = chunks
                session = self.open_session(text_only=True, no_history=True)
                self.assertEqual(self.reply(session, "transcript")["reply"], body + "…")

    def test_content_after_space_still_clips_at_the_bound(self):
        self.store.update_settings("codec", {"response_policy": "brief"})
        body = "x" * 649 + "."
        self.backend.sequence = [body, " ", "unseen words"]
        session = self.open_session(text_only=True, no_history=True)
        self.assertEqual(self.reply(session, "transcript")["reply"], "x" * 649 + "…")

    def test_policy_changes_are_not_instruction_revisions(self):
        self.store.update_settings("codec", {"prompt": "Modified instructions.", "no_history": True})
        revision, = self.store.character_revisions("codec")
        preview = self.store.preview_character_revision("codec", revision["id"])
        self.store.update_settings("codec", {"response_policy": "deliberate"})
        self.assertEqual(self.store.character_revisions("codec"), [revision])
        restored = self.store.restore_character_revision("codec", revision["id"], preview["expected_current"])
        self.assertEqual(restored["prompt"], CAST["codec"]["persona"])
        self.assertEqual(restored["response_policy"], "deliberate")
        self.assertTrue(restored["no_history"])
        self.assertEqual(restored["voice_slot"], "codec")

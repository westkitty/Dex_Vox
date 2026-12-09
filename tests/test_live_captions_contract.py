"""Reference fixtures shared with any future browser reducer; no live mic or model."""
from dataclasses import replace
import json
from pathlib import Path
import unittest

from cast_desk.live_captions import CaptionReducer, MAX_CAPTION_CHARS


class CaptionsContract(unittest.TestCase):
    def test_portable_lifecycle(self):
        folder = Path(__file__).with_name("fixtures")
        data = json.loads((folder / "live_captions_contract_v1.json").read_text())
        self.assertEqual(data["version"], 1)
        reducer, tickets = CaptionReducer(), {}
        for entry in data["events"]:
            with self.subTest(event=entry):
                action, key = entry["action"], entry["ticket"]
                if action == "begin":
                    tickets[key] = reducer.begin(entry["session"], entry["actor"], entry["turn"],
                                                 no_history=entry["no_history"])
                    self.assertIsNone(reducer.preview(tickets[key]))
                elif action == "update":
                    self.assertEqual(reducer.update(tickets[key], entry["sequence"], entry["stage"], entry["text"]),
                                     entry["applied"])
                    view = reducer.preview(tickets[key]) or {}
                    self.assertEqual(view.get("text"), entry["visible"])
                    self.assertEqual(view.get("stage"), entry["visible_stage"])
                elif action == "confirm":
                    self.assertEqual(reducer.confirm_final(tickets[key], entry["sequence"], entry["replacement"]),
                                     entry["answer"])
                elif action == "context":
                    self.assertEqual(reducer.context_after_reply_ack(
                        tickets[key], entry["sequence"], reply_acknowledged=entry["reply_acknowledged"]
                    ), entry["answer"])
                elif action == "interrupt":
                    self.assertEqual(reducer.interrupt(tickets[key]), entry["applied"])
                    self.assertIsNone(reducer.preview(tickets[key]))
                else:
                    self.fail("Unexpected fixture action: " + action)

    def test_forged_scope_and_cancelled_epoch_cannot_cross_turns(self):
        reducer = CaptionReducer()
        scope = reducer.begin("fixture", "codec", 1)
        for old in (replace(scope, event_session="other"), replace(scope, actor="mabel"), replace(scope, turn=2),
                    replace(scope, turn=True), replace(scope, epoch=True)):
            self.assertFalse(reducer.update(old, 1, "final", "This must not transfer."))
            self.assertFalse(reducer.interrupt(old))
        self.assertTrue(reducer.update(scope, 1, "partial", "Valid dot."))
        self.assertTrue(reducer.interrupt(scope))
        self.assertFalse(reducer.update(scope, 2, "final", "Late."))
        self.assertIsNone(reducer.confirm_final(scope, 2))
        self.assertIsNone(reducer.preview(scope))

    def test_bounds_and_malformed_updates_never_mutate_visible_data(self):
        reducer = CaptionReducer()
        self.assertRaises(ValueError, reducer.begin, "fixture", "../wrong", 1)
        self.assertRaises(ValueError, reducer.begin, "fixture", "codec", 1, no_history="false")
        scope = reducer.begin("fixture", "codec", 1)
        for sequence, stage, value in (
            (0, "partial", "zero sequence"), (True, "partial", "wrong type"),
            (2**31, "partial", "out of bounds"), (1, "maybe", "wrong stage"),
            (1, "partial", "x" * (MAX_CAPTION_CHARS + 1)),
            (1, "partial", "bad\x00"), (1, "final", "\ud800"), (1, "final", "   "),
        ):
            with self.subTest(sequence=sequence, stage=stage, value=value[:20]), self.assertRaises(ValueError):
                reducer.update(scope, sequence, stage, value)
        self.assertIsNone(reducer.preview(scope))
        self.assertTrue(reducer.update(scope, 1, "partial", "  "))
        self.assertEqual(reducer.preview(scope)["text"], "")

    def test_review_requires_stable_exact_final_and_only_accepts_once(self):
        reducer = CaptionReducer()
        scope = reducer.begin("fixture", "codec", 1, no_history=False)
        self.assertTrue(reducer.update(scope, 7, "final", "Raw final text."))
        self.assertFalse(reducer.update(scope, 8, "final", "Duplicate terminal."))
        self.assertIsNone(reducer.confirm_final(scope, 6))
        for value in ("", "x" * (MAX_CAPTION_CHARS + 1)):
            with self.assertRaises(ValueError):
                reducer.confirm_final(scope, 7, value)
        self.assertEqual(reducer.preview(scope)["text"], "Raw final text.")
        self.assertEqual(reducer.confirm_final(scope, 7, "Edited and accepted."), "Edited and accepted.")
        self.assertIsNone(reducer.confirm_final(scope, 7, "Cannot be sent twice."))
        self.assertIsNone(reducer.context_after_reply_ack(scope, 7, reply_acknowledged=1))
        self.assertEqual(reducer.context_after_reply_ack(scope, 7, reply_acknowledged=True),
                         "Edited and accepted.")

    def test_default_private_releases_final_text_after_confirming_reply(self):
        reducer = CaptionReducer()
        scope = reducer.begin("fixture", "codec", 1)
        self.assertTrue(reducer.update(scope, 1, "final", "Private text."))
        self.assertEqual(reducer.confirm_final(scope, 1), "Private text.")
        self.assertIsNone(reducer.preview(scope))
        self.assertIsNone(reducer.context_after_reply_ack(scope, 1, reply_acknowledged=True))

import tempfile
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

from cast_desk.director import DirectorDesk, ROUND_IDLE_SECONDS
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.profiles import ProfileStore
from cast_desk.studio import Problem, Studio


class LiveFixture(LiveDesk):
    """Record the internal exclusive argument; root provides the atomic live gate."""
    def __init__(self, backend, profiles):
        super().__init__(backend, profiles, synthetic=True)
        self.opened = []

    def start(self, speaker, *, exclusive=False, **options):
        self.opened.append((speaker, exclusive, options))
        return super().start(speaker, **options)


class DirectorTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.studio = Studio(home.name)
        self.profiles = ProfileStore(home.name)
        self.recognize = Mock(side_effect=AssertionError("Director reached microphone ASR"))
        self.render = Mock(side_effect=AssertionError("Director reached voice synthesis"))
        self.stream = Mock(side_effect=lambda payload, stop: iter(("Synthetic local answer.",)))
        engines = LiveEnginePorts(self.recognize, self.stream, self.render)
        backend = LiveBackend(self.studio, "fixture:chosen", None, engines=engines)
        backend.model_identity = Mock(return_value=("fixture:chosen", "installed-digest"))
        backend.verify_model_details = Mock()
        backend.check_model_pin = Mock()
        self.live = LiveFixture(backend, self.profiles)
        self.director = DirectorDesk(self.live)
        self.addCleanup(self.live.shutdown)
        self.addCleanup(self.director.shutdown)

    def start(self, **extra):
        return self.director.routes("start", {"speakers": ["codec", "projector"], **extra})

    def action(self, state, action, **extra):
        return self.director.routes(action, {"round": state["round"], **extra})

    def settle(self, state):
        end = monotonic() + 1.5
        while monotonic() < end:
            view = self.action(state, "poll")
            if not view["busy"]:
                return view
            sleep(.01)
        self.fail("Director turn did not settle")

    def test_manual_order_isolated_one_shots_and_no_storage_or_automatic_turn(self):
        self.profiles.update_settings("codec", {"prompt": "Fixture codec only."})
        self.profiles.update_settings("projector", {"prompt": "Fixture projector only."})
        note = self.profiles.save_recap("projector", "Private marker", "Never include previous private notes.")
        self.assertTrue(note["id"])
        before = self.studio.db.read_bytes()
        first = self.start(model="fixture:chosen", limit=2)
        self.assertEqual(first["state"], "ready")
        self.assertTrue(first["no_history"] and first["text_only"])
        self.assertEqual(first["next_speaker"], "codec")
        self.assertEqual(self.live.opened, [])
        self.stream.assert_not_called()
        with self.assertRaisesRegex(Problem, "current speaker"):
            self.action(first, "turn", speaker="projector", text="Out of order.")
        self.action(first, "turn", speaker="codec", text="Only the first question.")
        after_codec = self.settle(first)
        self.assertEqual(after_codec["result"], {"index": 1, "speaker": "codec", "text": "Synthetic local answer."})
        self.assertEqual(after_codec["next_speaker"], "projector")
        self.assertEqual(self.stream.call_count, 1)
        self.action(first, "turn", speaker="projector", text="Separately pose the second question.")
        after_both = self.settle(first)
        self.assertEqual(after_both["result"]["speaker"], "projector")
        self.assertEqual(after_both["state"], "complete")
        self.assertIsNone(after_both["next_speaker"])
        self.assertEqual(self.stream.call_count, 2)
        left, right = [call.args[0]["messages"] for call in self.stream.call_args_list]
        self.assertEqual(len(left), 2)
        self.assertEqual(len(right), 2)
        self.assertIn("Fixture codec only.", left[0]["content"])
        self.assertIn("Fixture projector only.", right[0]["content"])
        self.assertNotIn("first question", str(right))
        self.assertNotIn("Synthetic local answer.", str(right))
        self.assertNotIn("Never include", str(right))
        self.assertEqual([opened[0] for opened in self.live.opened], ["codec", "projector"])
        for _, exclusive, options in self.live.opened:
            self.assertTrue(exclusive)
            self.assertEqual(options, {"model": "fixture:chosen", "recap_id": None,
                                      "text_only": True, "no_history": True, "warm": False})
        self.assertEqual(self.live.release_occupancy()["open_sessions"], 0)
        self.assertEqual(self.studio.db.read_bytes(), before)
        self.recognize.assert_not_called()
        self.render.assert_not_called()

    def test_pause_stops_inflight_and_resume_does_not_replay_or_advance(self):
        entered, release = Event(), Event()

        def blocked(payload, stop):
            entered.set()
            release.wait(2)
            # A noncooperative fixture attempts to produce a late result.
            yield "Stale fixture answer."

        self.stream.side_effect = blocked
        state = self.start()
        self.action(state, "turn", speaker="codec", text="Cancel this in flight.")
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(1))
        self.assertEqual(self.action(state, "pause")["state"], "paused")
        resumed = self.action(state, "resume")
        self.assertEqual(resumed["state"], "ready")
        self.assertTrue(resumed["busy"])
        with self.assertRaisesRegex(Problem, "current reply"):
            self.action(state, "turn", speaker="codec", text="Nothing overlaps.")
        release.set()
        ready = self.settle(state)
        self.assertEqual((ready["completed"], ready["next_speaker"], ready["result"]), (0, "codec", None))
        self.assertEqual(self.stream.call_count, 1)
        self.stream.side_effect = lambda payload, stop: iter(("Fresh answer.",))
        self.action(state, "turn", speaker="codec", text="Deliberately start a fresh question.")
        self.assertEqual(self.settle(state)["result"]["text"], "Fresh answer.")

    def test_cancel_expiry_and_no_private_text_returns_for_other_token(self):
        state = self.start()
        with self.assertRaisesRegex(Problem, "not open"):
            self.director.routes("poll", {"round": "another-local-client"})
        with self.assertRaisesRegex(Problem, "Finish or cancel"):
            self.start()
        cancelled = self.action(state, "cancel")
        self.assertEqual(cancelled["state"], "cancelled")
        with self.assertRaisesRegex(Problem, "current reply"):
            self.action(state, "turn", speaker="codec", text="Closed round.")
        fresh = self.start()
        self.action(fresh, "turn", speaker="codec", text="Temporary text.")
        self.assertEqual(self.settle(fresh)["state"], "ready")
        with patch("cast_desk.director.time.monotonic", return_value=monotonic() + ROUND_IDLE_SECONDS + 1):
            self.director.reap()
        expired = self.action(fresh, "poll")
        self.assertEqual(expired["state"], "cancelled")
        self.assertIsNone(expired["result"])

    def test_no_round_opened_if_existing_live_session_and_bad_inputs_fail(self):
        open_session = self.live.start("mabel", text_only=True, no_history=True)["session"]
        self.addCleanup(self.live.close, open_session)
        with self.assertRaisesRegex(Problem, "End the current Live Talk"):
            self.start()
        self.live.close(open_session)
        for args in ({"speakers": ["codec", "codec"]}, {"speakers": ["codec", "not-cast"]},
                     {"speakers": ["codec", "mabel", "projector"], "limit": 2}, {"limit": 10},
                     {"mic": True}, {"model": []}):
            with self.subTest(args=args), self.assertRaises(Problem):
                self.start(**args)
        state = self.start()
        with self.assertRaises(Problem):
            self.action(state, "turn", speaker="codec", text="a" * 701)
        self.stream.assert_not_called()

    def test_model_failure_does_not_retry_or_open_audio_and_attempts_are_bounded(self):
        self.live.backend.model_identity.side_effect = Problem("Model missing.")
        state = self.start(limit=2)
        for _ in range(5):
            self.action(state, "turn", speaker="codec", text="Explicit attempt.")
            response = self.settle(state)
            self.assertEqual(response["completed"], 0)
            self.assertIsNone(response["result"])
        self.assertEqual(response["state"], "complete")
        self.assertIn("attempt limit", response["error"])
        self.assertEqual(self.live.backend.model_identity.call_count, 5)
        self.stream.assert_not_called()
        self.recognize.assert_not_called()
        self.render.assert_not_called()

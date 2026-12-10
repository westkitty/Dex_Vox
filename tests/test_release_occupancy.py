"""Release admission sees live, held, and silent text sessions without private details."""
import time
import unittest
from threading import Event, Lock, Thread
from unittest.mock import Mock, patch

from cast_desk.live import IDLE_SECONDS, LiveBackend, LiveDesk
from cast_desk.studio import Problem
from cast_desk.server import App


class ReleaseOccupancyTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.desk = LiveDesk(self.backend, synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def assert_occupancy(self, sessions, preparations=0, rehearsals=0):
        self.assertEqual(self.desk.release_occupancy(), {
            "open_sessions": sessions,
            "model_preparations": preparations,
            "pronunciation_rehearsals": rehearsals,
        })

    def test_silent_held_and_private_text_count_without_polling_or_transcript(self):
        self.assert_occupancy(0)
        listening = self.desk.start("codec")["session"]
        on_hold = self.desk.start("codec")["session"]
        held = self.desk.get(on_hold)
        held.hold()
        private = self.desk.start("codec", text_only=True, no_history=True)["session"]

        self.assert_occupancy(3)
        self.assertTrue(held.held)
        self.assertTrue(self.desk.get(private).no_history)
        self.desk.get(listening).transcript_mode()
        self.assert_occupancy(3)
        for token in (listening, on_hold, private):
            self.desk.close(token)
        self.assert_occupancy(0)

    def test_observing_occupancy_neither_extends_nor_evicts_a_session(self):
        token = self.desk.start("codec")["session"]
        held = self.desk.get(token)
        held.hold()
        held.last_use = time.monotonic() - IDLE_SECONDS - 2
        prior = held.last_use

        self.assert_occupancy(1)  # Conservative until the existing reaper closes it.
        self.assertFalse(held.done)
        self.assertEqual(held.last_use, prior)
        self.desk.reap()
        self.assertTrue(held.done)
        self.assert_occupancy(0)

    def test_reaper_keeps_a_session_refreshed_after_its_initial_expiry_check(self):
        token = self.desk.start("codec")["session"]
        session = self.desk.get(token)
        session.last_use = time.monotonic() - IDLE_SECONDS - 2
        expired = session.expired

        def sample_then_refresh(now):
            candidate = expired(now)
            if candidate:
                # A request already holding the session can refresh it after
                # the sweep's sample, before the reaper claims it for close.
                session.hold()
            return candidate

        with patch.object(session, "expired", side_effect=sample_then_refresh):
            self.desk.reap()
        self.assertFalse(session.done)
        self.assertTrue(session.held)
        self.assertIs(self.desk.get(token), session)
        self.assert_occupancy(1)

        session.last_use = time.monotonic() - IDLE_SECONDS - 2
        self.desk.reap()
        self.assertTrue(session.done)
        self.assert_occupancy(0)

    def test_model_preparation_is_visible_and_clears_after_failure(self):
        backend = LiveBackend(Mock(), "fixture", object())
        backend.ollama = Mock(side_effect=lambda path,*_: {"models":[{"name":"fixture","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]})
        self.desk.backend = backend
        entered, finish = Event(), Event()

        def warm(_model, _digest):
            entered.set()
            if not finish.wait(2):
                raise AssertionError("test did not release the preparation")
            raise RuntimeError("fixture failure")

        backend.warm = warm
        errors = []

        def prepare():
            try:
                self.desk.prepare_model()
            except Exception as exc:
                errors.append(str(exc))

        thread = Thread(target=prepare)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assert_occupancy(0, 1)
            with self.assertRaisesRegex(Problem, "model is loading"):
                with self.desk.pronunciation_slot():
                    self.fail("rehearsal must not overlap a preparation")
        finally:
            finish.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ["fixture failure"])
        self.assert_occupancy(0)

    def test_pronunciation_rehearsal_does_not_share_inference_and_clears_after_error(self):
        backend = LiveBackend(Mock(), "fixture", object())
        backend.ollama = Mock(side_effect=lambda path,*_: {"models":[{"name":"fixture","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]})
        backend.warm = Mock()
        self.desk.backend = backend
        token = self.desk.start("codec", text_only=True, no_history=True)["session"]
        with self.assertRaisesRegex(Problem, "current conversation"):
            with self.desk.pronunciation_slot():
                self.fail("rehearsal must not overlap a private text conversation")
        self.desk.close(token)

        with self.assertRaisesRegex(RuntimeError, "failed rehearsal"):
            with self.desk.pronunciation_slot():
                self.assert_occupancy(0, rehearsals=1)
                with self.assertRaisesRegex(Problem, "pronunciation rehearsal"):
                    self.desk.start("codec", text_only=True)
                with self.assertRaisesRegex(Problem, "pronunciation rehearsal"):
                    self.desk.prepare_model()
                with self.assertRaisesRegex(Problem, "pronunciation rehearsal"):
                    with self.desk.pronunciation_slot():
                        self.fail("two simultaneous rehearsals are not allowed")
                backend.warm.assert_not_called()
                raise RuntimeError("failed rehearsal")
        self.assert_occupancy(0)
        self.desk.start("codec", text_only=True)
        self.assert_occupancy(1)


class ForegroundReleaseOccupancyTests(unittest.TestCase):
    def test_non_session_foreground_work_reports_nonidle_without_new_metadata(self):
        app = App.__new__(App)
        app.studio = Mock()
        app.talking = Lock()
        app.live = Mock()
        app.director = Mock()
        app.comparison = Mock()
        app.spoken_translation = Mock()
        app.spoken_translation.busy.return_value = False
        app.spoken_roundtable = Mock()
        app.spoken_roundtable.busy.return_value = False

        def live_counts():
            return {"open_sessions": 0, "model_preparations": 0, "pronunciation_rehearsals": 0}

        app.live.release_occupancy.side_effect = live_counts
        app.director.busy.return_value = False
        app.comparison.busy.return_value = True  # even before first/between two sessions
        self.assertEqual(app.routes("/api/release-occupancy", {}), {**live_counts(), "open_sessions": 1})
        with self.assertRaisesRegex(Problem, "foreground reply"):
            app.routes("/api/live/prepare-model", {})
        app.live.prepare_model.assert_not_called()
        app.comparison.busy.return_value = False
        app.director.busy.return_value = True
        self.assertEqual(app.routes("/api/release-occupancy", {})["open_sessions"], 1)
        app.director.busy.return_value = False
        with app.talking:
            self.assertEqual(app.routes("/api/release-occupancy", {})["open_sessions"], 1)
        self.assertEqual(app.routes("/api/release-occupancy", {}), live_counts())
        app.spoken_roundtable.busy.return_value = True
        self.assertEqual(app.routes("/api/release-occupancy", {}), {**live_counts(), "open_sessions": 1})
        with self.assertRaisesRegex(Problem, "End the spoken round"):
            app.routes("/api/live/start", {})
        app.live.start.assert_not_called()

"""Synthetic, text-free timelines: no microphone, labels from recordings or model."""
import dataclasses
import unittest
from unittest.mock import patch

from cast_desk import diarization_lab
from cast_desk.diarization_lab import ConsentRequired, EvaluationGate, Segment


class DiarizationLabTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.gate = EvaluationGate(2, clock=lambda: self.now)
        self.permit = self.approve()

    def approve(self):
        return self.gate.authorize(enabled=True, decisions={"P1": True, "P2": True})

    def score(self, duration, reference, hypothesis):
        return self.gate.score(self.permit, duration, reference, hypothesis)

    def test_permuted_labels_keep_all_speech_including_overlap_correct(self):
        report = self.score(
            2500, [Segment(0, 1500, "P1"), Segment(1000, 2000, "P2")],
            [Segment(1000, 2000, "S1"), Segment(0, 1500, "S8")],
        )
        self.assertEqual((report.reference_speaker_ms, report.reference_overlap_wall_ms), (2500, 500))
        self.assertEqual(report.error_rate, 0.0)
        self.assertEqual(report.correct_speaker_ms, 2500)
        self.assertNotIn("S8", repr(dataclasses.asdict(report)))
        self.assertNotIn("P1", repr(dataclasses.asdict(report)))

    def test_timed_counts_separate_missed_overlap_confusion_and_false_alarm(self):
        report = self.score(
            3500,
            [Segment(0, 1000, "P1"), Segment(500, 2000, "P2"), Segment(2200, 2800, "P1")],
            [Segment(0, 1000, "S1"), Segment(1000, 1800, "S2"),
             Segment(1800, 2000, "S1"), Segment(2200, 2800, "S1"), Segment(3000, 3300, "S2")],
        )
        self.assertEqual(report.reference_speaker_ms, 3100)
        self.assertEqual(report.correct_speaker_ms, 2400)
        self.assertEqual(report.missed_speech_ms, 500)
        self.assertEqual(report.confused_speaker_ms, 200)
        self.assertEqual(report.false_alarm_ms, 300)
        self.assertAlmostEqual(report.error_rate, 1000 / 3100)

    def test_mapping_is_globally_optimal_not_greedy(self):
        # Pair weights: S1-P1=6, S1-P2=5, S2-P1=5, S2-P2=0.
        report = self.score(
            16, [Segment(0, 6, "P1"), Segment(6, 11, "P2"), Segment(11, 16, "P1")],
            [Segment(0, 11, "S1"), Segment(11, 16, "S2")],
        )
        self.assertEqual(report.correct_speaker_ms, 10)
        self.assertEqual(report.confused_speaker_ms, 6)

    def test_anonymous_prediction_is_voice_not_silence_or_a_matched_identity(self):
        report = self.score(
            2000, [Segment(0, 1000, "P1")],
            [Segment(0, 1500, None), Segment(900, 1600, None), Segment(100, 200, None)],
        )
        self.assertEqual(report.anonymous_hypothesis_wall_ms, 1600)
        self.assertEqual(report.confused_speaker_ms, 1000)
        self.assertEqual(report.false_alarm_ms, 600)
        self.assertEqual(report.missed_speech_ms, 0)
        self.assertEqual(report.error_rate, 1.6)
        with self.assertRaises(ValueError):
            self.score(2000, [Segment(0, 10, None)], [])
        with self.assertRaises(ValueError):
            self.score(2000, [Segment(0, 10, "P3")], [])

    def test_duplicates_coalesce_and_silence_does_not_report_perfect_der(self):
        report = self.score(
            3000, [], [Segment(0, 500, "S1"), Segment(100, 600, "S1"), Segment(600, 650, "S1")],
        )
        self.assertEqual(report.false_alarm_ms, 650)
        self.assertIsNone(report.error_rate)
        self.assertIsNone(self.score(3000, [], []).error_rate)

    def test_requires_global_opt_in_and_each_exact_participant_yes(self):
        for enabled, decisions in (
            (False, {"P1": True, "P2": True}), (1, {"P1": True, "P2": True}),
            (True, {"P1": True, "P2": False}), (True, {"P1": True}),
            (True, {"P1": True, "P2": 1}), (True, {"P1": True, "P2": True, "P3": True}),
        ):
            with self.subTest(enabled=enabled, decisions=decisions):
                with self.assertRaises(ConsentRequired):
                    self.gate.authorize(enabled=enabled, decisions=decisions)
                # A failed fresh consent decision must invalidate old permission.
                with self.assertRaises(ConsentRequired):
                    self.score(10, object(), object())
                self.permit = self.approve()

    def test_refuses_missing_stale_replayed_revoked_or_foreign_permission_before_scoring(self):
        newer = self.approve()
        foreign = EvaluationGate(2).authorize(enabled=True, decisions={"P1": True, "P2": True})
        with patch.object(diarization_lab, "_score", side_effect=AssertionError("data was evaluated")):
            for ticket in (None, self.permit, foreign):
                with self.subTest(ticket=ticket), self.assertRaises(ConsentRequired):
                    self.gate.score(ticket, 10, [], [])
            self.gate.revoke()
            with self.assertRaises(ConsentRequired):
                self.gate.score(newer, 10, [], [])
            self.permit = self.approve()
            self.now += 900.0
            with self.assertRaises(ConsentRequired):
                self.score(10, [], [])
            self.now -= 900.0
            with self.assertRaises(ConsentRequired):
                self.score(10, [], [])  # failed expiry must not be resuscitated

    def test_revoked_while_scoring_drops_the_aggregate(self):
        score = diarization_lab._score
        def revoke_during_work(*args):
            result = score(*args)
            self.gate.revoke()
            return result
        with patch.object(diarization_lab, "_score", side_effect=revoke_during_work):
            with self.assertRaises(ConsentRequired):
                self.score(10, [Segment(0, 10, "P1")], [Segment(0, 10, "S1")])

    def test_refuses_out_of_scope_time_labels_and_unbounded_annotation_inputs(self):
        for duration, reference, hypothesis in (
            (True, [], []), (0, [], []), (3600001, [], []),
            (10, [Segment(0, 11, "P1")], []), (10, [Segment(0, 0, "P1")], []),
            (10, [Segment(True, 2, "P1")], []), (10, [], [Segment(0, 5, "NAME")]),
            (10, [], [Segment(0, 5, "S99")]), (10, (), iter(())),
            (10, [], [Segment(0, 5, "S1")] * 2049),
        ):
            with self.subTest(duration=duration, hypotheses=type(hypothesis)), self.assertRaises(ValueError):
                self.score(duration, reference, hypothesis)

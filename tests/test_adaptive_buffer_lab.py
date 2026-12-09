"""Deterministic comparisons; no WebAudio, devices, transcripts, or wall-clock."""
import json
import subprocess
import sys
import unittest

from scripts.adaptive_buffer_lab import Adaptive, Chunk, FIXED_SAFETY_MS, Turn, compare, run_turn


class AdaptiveBufferFixtures(unittest.TestCase):
    def test_current_schedule_and_explicit_gap_match_decode_ready_rule(self):
        fixture = Turn("late second decode", (Chunk(600, 250), Chunk(900, 250)), drained_ms=925)
        current = run_turn(fixture, FIXED_SAFETY_MS)
        self.assertEqual(current.first_play_ms, 630)
        self.assertEqual(current.playback_gap_ms, 50)
        self.assertEqual(current.playback_gaps, 1)
        self.assertEqual(current.ack_ms, 1180)
        self.assertEqual(current.observed_required_startup_ms, 80)
        self.assertEqual(run_turn(fixture, 80).playback_gap_ms, 0)

    def test_causal_learned_improvement_and_latency_tradeoffs_are_visible(self):
        report = compare()
        self.assertFalse(report["runtime_changed"])
        initial, repeated, settled = report["scenarios"]["repeat-jitter"]
        self.assertEqual(initial["methods"]["adaptive"]["playback_gap_ms"], 50)
        self.assertEqual(repeated["methods"]["current"]["playback_gap_ms"], 50)
        self.assertEqual(repeated["methods"]["adaptive"]["playback_gap_ms"], 0)
        self.assertEqual(repeated["methods"]["adaptive"]["additional_first_play_ms"], 50)
        self.assertEqual(settled["methods"]["adaptive"]["additional_first_play_ms"], 50)
        burst, near_budget, recovered = report["scenarios"]["late-burst"]
        self.assertEqual(burst["methods"]["adaptive"]["playback_gap_ms"], 200)
        self.assertEqual(burst["methods"]["fixed-startup"]["playback_gap_ms"], 110)
        self.assertEqual(near_budget["methods"]["current"]["first_play_ms"], 1960)
        self.assertEqual(near_budget["methods"]["adaptive"]["first_play_ms"], 2050)
        self.assertTrue(near_budget["methods"]["adaptive"]["misses_fixture_first_play_target"])
        self.assertFalse(near_budget["methods"]["current"]["misses_fixture_first_play_target"])
        self.assertEqual(recovered["methods"]["adaptive"]["startup_lead_ms"], FIXED_SAFETY_MS)
        self.assertEqual(report["scenarios"]["route-reset"][0]["methods"]["adaptive"]["startup_lead_ms"],
                         FIXED_SAFETY_MS)
        self.assertTrue(report["assessment"]["decision"].startswith("Keep current live policy"))

    def test_cancellation_revokes_queued_audio_suppresses_terminal_ack_and_does_not_train(self):
        before, during, fresh = compare()["scenarios"]["cancel-and-replace"]
        for scenario in (before, during):
            for result in scenario["methods"].values():
                self.assertEqual(result["audible_after_cutoff_ms"], 0)
                self.assertIsNone(result["ack_ms"])
                self.assertIsNone(result["observed_required_startup_ms"])
                self.assertGreater(result["stale_events_dropped"], 0)
        self.assertIsNone(before["methods"]["fixed-startup"]["first_play_ms"])
        self.assertEqual(before["methods"]["fixed-startup"]["revoked_nodes"], 2)
        self.assertIsNotNone(during["methods"]["current"]["first_play_ms"])
        self.assertGreater(during["methods"]["current"]["clipped_audio_ms"], 0)
        self.assertEqual(fresh["methods"]["adaptive"]["startup_lead_ms"], FIXED_SAFETY_MS)
        self.assertIsNotNone(fresh["methods"]["adaptive"]["ack_ms"])

    def test_guard_refuses_overflow_bounded_fixture_and_bad_input(self):
        overflow = Turn("overflow", (Chunk(100, 18000), Chunk(110, 18000), Chunk(120, 500)),
                        drained_ms=220)
        result = run_turn(overflow, FIXED_SAFETY_MS)
        self.assertTrue(result.overflow)
        self.assertEqual(result.revoked_nodes, 2)
        self.assertIsNone(result.ack_ms)
        self.assertIsNone(result.observed_required_startup_ms)
        learner = Adaptive()
        learner.observe(result)
        self.assertEqual(learner.startup_ms, FIXED_SAFETY_MS)
        with self.assertRaises(ValueError):
            run_turn(overflow, 121)
        with self.assertRaises(ValueError):
            Turn("reordered", (Chunk(100, 1), Chunk(10, 1)), drained_ms=120)
        with self.assertRaises(ValueError):
            Turn("too many", (Chunk(100, 1),) * 6, drained_ms=120)

    def test_cli_stable_json_contains_fixture_inputs_and_never_claims_hardware(self):
        raw = subprocess.check_output([sys.executable, "scripts/adaptive_buffer_lab.py"], text=True)
        self.assertEqual(json.loads(raw), compare())
        self.assertEqual(raw, subprocess.check_output([sys.executable, "scripts/adaptive_buffer_lab.py"], text=True))
        self.assertIn("not real audio", raw)

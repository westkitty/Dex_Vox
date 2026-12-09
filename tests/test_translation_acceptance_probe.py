"""Only synthetic text and virtual stage timings are checked here."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.translation_acceptance_probe import (
    CASES, MAX_CANDIDATE_BYTES, TurnFixture, assess_fixture_translation, build_report, read_candidate_file,
)


class TranslationAcceptanceFixture(unittest.TestCase):
    def test_two_explicit_cases_per_direction_keep_order_and_do_not_certify_runtime(self):
        report = build_report()
        self.assertFalse(report["enabled"])
        self.assertEqual(report["acceptance"], "synthetic_fixtures_only")
        self.assertEqual(report["translation_input"], "checked_in_canned_fixtures")
        self.assertEqual([(row["source_language"], row["target_language"]) for row in report["cases"]],
                         [("en", "es"), ("es", "en")] * 2)
        self.assertTrue(all(row["fixture_checks_passed"] for row in report["cases"]))
        first = report["replay"]["receipts"][0]
        self.assertEqual([row["phase"] for row in first["events"]],
                         ["asr_final", "translation_final", "tts_play", "playback_ack"])
        self.assertEqual([row["language"] for row in first["events"]], ["en", "es", "es", "es"])
        self.assertEqual(first["elapsed_fixture_ms"], 885)
        self.assertEqual(first["outcome"], "acknowledged")

    def test_fails_locale_numbers_malformed_mixed_terms_and_scoped_negation(self):
        decimal, quoted, mixed, named = CASES
        wrong_decimal = assess_fixture_translation(decimal, decimal.fixture_translation.replace("1.240,50", "1,240.50"))
        self.assertFalse(wrong_decimal["numbers_preserved_in_order"])
        swapped = assess_fixture_translation(decimal, "Dile a Codec que marca 1.204,50, no 1.240,50.")
        self.assertFalse(swapped["numbers_preserved_in_order"])
        wrong_terms = assess_fixture_translation(quoted, "Do not press Start Call before 7:03. Tell Mabel.")
        self.assertFalse(wrong_terms["fixed_code_switched_terms_and_time_preserved"])
        self.assertFalse(wrong_terms["numbers_preserved_in_order"])
        unrelated_negative = assess_fixture_translation(mixed, "No cambies a Codec; conserva solo lectura y reemplaza el archivo.")
        self.assertFalse(unrelated_negative["scoped_negation_preserved"])
        missing_name = assess_fixture_translation(named, "The person is at platform 12, not at platform 21.")
        self.assertFalse(missing_name["names_preserved"])
        self.assertTrue(missing_name["scoped_negation_preserved"])

    def test_early_and_audible_cancellation_never_acknowledge_stale_turns(self):
        report = build_report()["replay"]
        first, second = report["receipts"][-2:]
        self.assertEqual([r["phase"] for r in first["events"]], ["asr_final"])
        self.assertEqual([r["phase"] for r in second["events"]], ["asr_final", "translation_final", "tts_play"])
        self.assertEqual((first["outcome"], second["outcome"]), ("cancelled", "cancelled"))
        self.assertEqual(report["stale_events_dropped"], 3)

    def test_turn_contract_rejects_ambiguous_directions_out_of_order_stage_and_late_frames(self):
        fixture = TurnFixture()
        with self.assertRaisesRegex(ValueError, "explicitly"):
            fixture.begin("auto", "es", 0)
        g = fixture.begin("en", "es", 0)
        with self.assertRaisesRegex(ValueError, "prior"):
            fixture.begin("es", "en", 20)
        with self.assertRaisesRegex(ValueError, "wrong language"):
            fixture.stage(g, "asr_final", "es", 20)
        with self.assertRaisesRegex(ValueError, "out of order"):
            fixture.stage(g, "translation_final", "es", 20)
        self.assertTrue(fixture.stage(g, "asr_final", "en", 20))
        self.assertTrue(fixture.cancel(g, 25))
        g2 = fixture.begin("es", "en", 30)
        self.assertFalse(fixture.stage(g, "translation_final", "es", 35))
        self.assertTrue(fixture.stage(g2, "asr_final", "es", 40))
        with self.assertRaisesRegex(ValueError, "backwards"):
            fixture.stage(g2, "translation_final", "en", 10)
        self.assertTrue(fixture.stage(g2, "translation_final", "en", 50))

    def test_cli_local_candidate_failure_is_nonzero_without_leaking_text_or_enabling(self):
        with TemporaryDirectory() as folder:
            p = Path(folder) / "candidate.json"
            data = {case.name: case.fixture_translation for case in CASES}
            data[CASES[0].name] = "PRIVATE_FIXTURE_MARKER"
            p.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(read_candidate_file(p), data)
            result = subprocess.run([sys.executable, "scripts/translation_acceptance_probe.py",
                                     "--candidate-file", str(p)], capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertNotIn("PRIVATE_FIXTURE_MARKER", result.stdout + result.stderr)
            self.assertNotIn(folder, result.stdout + result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["translation_input"], "local_fixture_candidates")
            self.assertFalse(report["enabled"])
            self.assertFalse(report["cases"][0]["fixture_checks_passed"])
            p.write_bytes(b" " * (MAX_CANDIDATE_BYTES + 1))
            with self.assertRaises(ValueError):
                read_candidate_file(p)

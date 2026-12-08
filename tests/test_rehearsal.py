import json
from pathlib import Path
import unittest
from unittest.mock import patch

from cast_desk.rehearsal import run_suite
from cast_desk.studio import Problem

SUITE=Path(__file__).resolve().parents[1]/"scripts"/"rehearsal-v1.json"


class ScriptedRehearsal(unittest.TestCase):
    def test_default_suite_is_isolated_and_redacted(self):
        with patch("cast_desk.live.LiveBackend.generate",side_effect=AssertionError("No production inference")), \
             patch("cast_desk.live.LiveBackend.hear",side_effect=AssertionError("No production recognition")):
            suite=json.loads(SUITE.read_bytes())
            report=run_suite(suite)
        self.assertEqual(report["evidence"],"synthetic-only")
        self.assertEqual([c["status"] for c in report["cases"]],["pass"]*3)
        self.assertNotIn("Correct fixture phrase.",json.dumps(report))

    def test_bad_case_fails_at_precise_step(self):
        suite={"version":1,"cases":[{"id":"bad-count","mode":"text","no_history":True,
                                     "steps":[{"op":"expect_calls","value":1}]}]}
        row=run_suite(suite)["cases"][0]
        self.assertEqual((row["status"],row["step"],row["operation"]),("fail",1,"expect_calls"))

    def test_reject_unknown_ops_and_duplicate_ids(self):
        suite=json.loads(SUITE.read_bytes())
        suite["cases"].append(suite["cases"][0])
        with self.assertRaisesRegex(Problem,"unique"):
            run_suite(suite)
        suite["cases"].pop()
        suite["cases"][0]["steps"].append({"op":"upload","value":"fixture"})
        with self.assertRaisesRegex(Problem,"Unknown"):
            run_suite(suite)

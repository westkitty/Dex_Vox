import json
from pathlib import Path
import subprocess
import sys

import tempfile
import unittest

from cast_desk.canon_checks import review


class CanonChecksTest(unittest.TestCase):
    def test_shared_browser_contract_vectors(self):
        cases = json.loads((Path(__file__).parent / "fixtures" / "canon_contract_conformance.json").read_text())
        for case in cases:
            with self.subTest(case=case["name"]):
                if "error" in case:
                    with self.assertRaises(ValueError) as err:
                        review(case["contract"], case["draft"])
                    self.assertEqual(str(err.exception), case["error"])
                else:
                    findings = case["findings"]
                    self.assertEqual(review(case["contract"], case["draft"]), {
                        "version": 1, "rules_total": len(case["contract"]["rules"]),
                        "rules_checked": case["checked"], "findings": findings,
                        "verdict": "human_review_needed" if findings else "no_literal_flags",
                        "semantic_verdict": "not_assessed",
                    })

    def test_checks_literals_with_unicode_boundaries_and_manual_flags(self):
        rules = {"version": 1, "rules": [
            {"kind": "require", "phrases": ["Beacon Station", "east gate"], "when": "signal"},
            {"kind": "avoid", "phrases": ["king", "north gate"]},
            {"kind": "review", "phrases": ["Ruun’s oath"]},
            {"kind": "require", "phrases": ["private code"], "when": "sirens"},
        ]}
        result = review(rules, "Signal: ＢＥＡＣＯＮ station; walking to the north gate with RUUN'S OATH.")
        self.assertEqual(result["findings"], [
            {"rule": 1, "finding": "required_phrase_missing", "count": 1},
            {"rule": 2, "finding": "avoided_phrase_found", "count": 1},
            {"rule": 3, "finding": "human_review", "count": 1},
        ])
        self.assertEqual((result["rules_total"], result["rules_checked"]), (4, 3))
        self.assertEqual(result["semantic_verdict"], "not_assessed")
        self.assertNotIn("beacon", json.dumps(result).lower())


    def test_malformed_rules_fail_closed_even_without_gate_match(self):
        for rule in (
            {"kind": "avoid", "phrases": [""]}, {"kind": "match", "phrases": ["name"]},
            {"kind": "review", "phrases": ["red", "RED"]},
            {"kind": "review", "phrases": ["red"], "when": "  "},
            {"kind": "review", "phrases": ["red"], "other": True},
        ):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                review({"version": 1, "rules": [rule]}, "text")


    def test_cli_refuses_shared_files_symlinks_and_duplicate_keys(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tmp_path = Path(directory.name)
        cli = Path(__file__).resolve().parents[1] / "scripts" / "dex_vox_canon.py"
        src = tmp_path / "private.json"
        src.write_text('{"version":1,"rules":[{"kind":"avoid","phrases":["private-term"]}]}')
        src.chmod(0o600)

        def run(path):
            return subprocess.run([sys.executable, str(cli), "--contract", str(path)],
                                  input="Private term in an example.", text=True, capture_output=True, timeout=5)

        proc = run(src)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "human_review_needed")
        self.assertNotIn("private", proc.stdout.lower())
        link = tmp_path / "link"
        link.symlink_to(src)
        self.assertEqual(run(link).returncode, 2)
        src.chmod(0o644)
        self.assertEqual(run(src).returncode, 2)
        src.chmod(0o600)
        src.write_text('{"version":1,"version":1,"rules":[]}')
        self.assertEqual(run(src).returncode, 2)


    def test_no_flags_does_not_claim_semantic_correctness(self):
        rules = {"version": 1, "rules": [{"kind": "avoid", "phrases": ["king"]}]}
        self.assertEqual(review(rules, "The road is overgrown.")["verdict"], "no_literal_flags")
        with self.assertRaises(ValueError):
            review(rules, "x" * 16_385)

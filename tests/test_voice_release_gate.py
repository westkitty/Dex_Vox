import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.voice_release_gate import (BadReceipt, SOAK_MS, evaluate, load_records,
                                        observe_soak, synthetic_fixture)

SID = "12" * 16


def hardware():
    return [
        {"kind": "session", "session_id": SID, "outcome": "closed", "source": "hardware",
         "duration_ms": SOAK_MS, "platform": "Darwin", "machine": "arm64", "audio_path": "physical",
         "measurement": "web-audio-output-clock"},
        *[{"kind": "turn", "session_id": SID, "turn_id": i + 1, "outcome": "played",
           "mic_to_ear_ms": 900 if i < 20 else 1700,
           "elapsed_ms": 30_000 + 75_000*i} for i in range(24)],
        *[{"kind": "turn", "session_id": SID, "turn_id": i + 25, "outcome": "interrupted", "elapsed_ms": 150_000 + 500_000*i}
          for i in range(3)],
    ]


class ReleaseGateTest(unittest.TestCase):
    def assess(self, rows, **kwargs):
        return evaluate(rows, mode="hardware", **({"attested": True, "observed_ms": SOAK_MS} | kwargs))

    def test_played_without_measurement_is_not_a_failed_turn(self):
        from scripts.voice_release_gate import evaluate, synthetic_fixture
        rows=synthetic_fixture()
        rows[0]["receipt_version"]=2
        rows.append({"kind":"turn","session_id":rows[0]["session_id"],"turn_id":4,"outcome":"played_unmeasured"})
        result=evaluate(rows,mode="fixture")
        self.assertEqual(result["played"],3)
        self.assertEqual(result["measured_played"],2)
        self.assertEqual(result["failed"],0)
        self.assertFalse(result["checks"]["all_played_turns_measured"])
        self.assertEqual(result["status"],"fail")

    def test_synthetic_may_pass_ci_but_never_hardware(self):
        result = evaluate(synthetic_fixture(), mode="fixture")
        self.assertEqual(result["status"], "pass")
        self.assertFalse(result["hardware_gate_passed"])
        with self.assertRaises(BadReceipt):
            self.assess(synthetic_fixture())

    def test_hardware_pass_is_explicitly_an_estimate_without_acoustic_measurement(self):
        report = self.assess(hardware())
        self.assertTrue(report["hardware_gate_passed"])
        self.assertEqual(report["evidence"], "apple_silicon_output_clock_estimate")
        self.assertEqual(report["p50_ms"], 900)
        self.assertEqual(report["p95_ms"], 1700)
        self.assertFalse(self.assess(hardware(), require_acoustic=True)["hardware_gate_passed"])
        measured = hardware()
        measured[0]["measurement"] = "acoustic-loopback"
        self.assertTrue(self.assess(measured, require_acoustic=True)["hardware_gate_passed"])

    def test_hardware_needs_duration_both_clocks_and_attestation(self):
        rows = hardware()
        rows[0]["duration_ms"] -= 1
        self.assertFalse(self.assess(rows)["hardware_gate_passed"])
        self.assertFalse(self.assess(hardware(), observed_ms=None)["hardware_gate_passed"])
        self.assertFalse(self.assess(hardware(), observed_ms=SOAK_MS-1)["hardware_gate_passed"])
        self.assertFalse(self.assess(hardware(), attested=False)["hardware_gate_passed"])
        rows[0]["duration_ms"] = SOAK_MS + 5001
        self.assertFalse(self.assess(rows)["hardware_gate_passed"])

    def test_idle_time_is_not_a_soak(self):
        rows = hardware()
        for i, row in enumerate(rows[1:]):
            row["elapsed_ms"] = 2_000 + 2_000*i
        self.assertFalse(self.assess(rows)["checks"]["played_in_each_five_minute_window"])
        del rows[-1]["elapsed_ms"]
        with self.assertRaises(BadReceipt):
            self.assess(rows)

    def test_failed_turns_and_tail_latency_prevent_release(self):
        rows = hardware()
        rows[21]["mic_to_ear_ms"] = rows[22]["mic_to_ear_ms"] = 2300
        self.assertFalse(self.assess(rows)["checks"]["p95_at_most_2000_ms"])
        rows = hardware()
        rows[-1]["outcome"] = "failed"
        report = self.assess(rows)
        self.assertFalse(report["hardware_gate_passed"])
        self.assertFalse(report["checks"]["no_failed_turns"])

    def test_rejects_duplicate_stale_and_private_fields(self):
        for key, value in [("text","not necessary"), ("voice","secret"), ("audio",[]) ]:
            rows = hardware()
            rows[-1][key] = value
            with self.assertRaises(BadReceipt):
                self.assess(rows)
        rows = hardware()
        rows[-1]["turn_id"] = rows[-2]["turn_id"]
        with self.assertRaises(BadReceipt):
            self.assess(rows)
        rows = hardware()
        rows[-1]["session_id"] = "13" * 16
        with self.assertRaises(BadReceipt):
            self.assess(rows)
        rows = hardware()
        rows[1]["mic_to_ear_ms"] = True
        with self.assertRaises(BadReceipt):
            self.assess(rows)

    def test_json_array_and_jsonl_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "receipt")
            rows = synthetic_fixture()
            path.write_text(json.dumps(rows))
            self.assertEqual(load_records(path), rows)
            path.write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(load_records(path), rows)
            path.write_text('{"kind":"session","kind":"turn"}\n{}')
            with self.assertRaises(BadReceipt):
                load_records(path)

    def test_refuses_old_file_and_wrong_platform(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "receipt")
            with patch("scripts.voice_release_gate.platform.system", return_value="Linux"):
                with self.assertRaisesRegex(BadReceipt, "Apple Silicon"):
                    observe_soak(path, False)
            path.touch()
            with (patch("scripts.voice_release_gate.platform.system", return_value="Darwin"),
                  patch("scripts.voice_release_gate.platform.machine", return_value="arm64")):
                with self.assertRaisesRegex(BadReceipt, "fresh receipt"):
                    observe_soak(path, False)

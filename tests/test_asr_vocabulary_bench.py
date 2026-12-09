from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import types
import unittest
from unittest.mock import patch
import wave

from scripts.asr_vocabulary_bench import (
    LabError, _VocabularyWorker, load_corpus, result_report, run_installed, score_pairs,
)


def pcm_wav(number):
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, 16_000, 0, "NONE", ""))
        wav.writeframes(number.to_bytes(2, "little") * 64_000)
    return output.getvalue()


def sha(data):
    return sha256(data).hexdigest()


class PairedVocabularyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.manifest = self.root / "corpus.json"
        self.references = [
            ("Tell Saoirse to leave.", ["Saoirse"]),
            ("It belongs to Cwm Idwal.", ["Cwm Idwal"]),
            ("Turn the light off.", []),
            ("Put it over there.", []),
        ]
        self.data = {"schema": 1, "language": "en", "hints": ["Saoirse", "Cwm Idwal"], "cases": []}
        for number, (expected, critical) in enumerate(self.references, 1):
            wav = pcm_wav(number)
            path = self.root / f"recording{number}.wav"
            path.write_bytes(wav)
            self.data["cases"].append({"id": f"clip-{number}", "wav": path.name, "sha256": sha(wav),
                                       "expected": expected, "critical": critical,
                                       "group": "names" if critical else "ordinary"})

    def save(self):
        data = json.dumps(self.data, ensure_ascii=False).encode()
        self.manifest.write_bytes(data)
        return sha(data)

    def test_same_pcm_in_both_arms_counterbalances_warm_order_and_detects_tradeoff(self):
        cases, hints = load_corpus(self.manifest, self.save())
        attempts = []
        clock = iter(float(i) / 100 for i in range(36)).__next__

        def decode(pcm, use):
            number = int.from_bytes(pcm[:2], "little")
            attempts.append((number, bool(use)))
            self.assertIs(pcm, cases[number - 1].pcm)
            self.assertEqual(use, hints if use else ())
            if not use and number == 1:
                return "Tell Soria to leave."
            if use and number == 3:
                return "Turn the light off, Saoirse."
            return self.references[number - 1][0]

        raw = score_pairs(cases, hints, decode, 2, clock=clock)
        report = result_report(raw)
        self.assertEqual(attempts[:2], [(3, False), (3, True)])
        measured = attempts[2:]
        self.assertEqual(measured[:8], [(1, False), (1, True), (2, True), (2, False),
                                        (3, False), (3, True), (4, True), (4, False)])
        self.assertEqual(Counter(measured), {(n, arm): 2 for n in range(1, 5) for arm in (True, False)})
        self.assertEqual(report["evidence"], "synthetic_fixture")
        self.assertEqual(report["paired_samples"], 8)
        plain, hinted = (report["arms"][arm] for arm in ("unhinted", "hinted"))
        self.assertEqual((plain["target_hits"], hinted["target_hits"]), (2, 4))
        self.assertEqual((plain["ordinary_wer"], hinted["ordinary_wer"]), (0, .125))
        self.assertEqual((plain["ordinary_hint_insertions"], hinted["ordinary_hint_insertions"]), (0, 2))
        self.assertEqual((plain["p50_ms"], hinted["p95_ms"]), (10, 10))
        redacted = json.dumps(report, ensure_ascii=False)
        for private in ("Saoirse", "Cwm Idwal", "Turn the", "recording", str(self.root)):
            self.assertNotIn(private, redacted)

    def test_reject_unpinned_data_and_corpus_not_prevalidated_for_same_hints(self):
        digest = self.save()
        path = self.root / "recording1.wav"
        path.write_bytes(pcm_wav(42))
        with self.assertRaises(LabError): load_corpus(self.manifest, digest)
        path.write_bytes(pcm_wav(1))
        self.data["cases"][2]["expected"] = "Talk to Saoirse."
        with self.assertRaises(LabError): load_corpus(self.manifest, self.save())
        self.data["cases"][2]["expected"] = "Turn the light off."
        self.data["cases"][1]["critical"] = []
        with self.assertRaises(LabError): load_corpus(self.manifest, self.save())
        self.data["cases"][1]["critical"] = ["Cwm Idwal"]
        self.data["hints"].append("Cwm Idwal")
        with self.assertRaises(LabError): load_corpus(self.manifest, self.save())

    def test_refuse_aborted_timing_and_inconsistent_arm_denominators(self):
        cases, hints = load_corpus(self.manifest, self.save())
        with self.assertRaises(LabError):
            score_pairs(cases, hints, lambda *_: None, 2)
        result = score_pairs(cases, hints, lambda *_: "A neutral fixture.", 2)
        result["hinted"][3] += 1
        with self.assertRaises(LabError):
            result_report(result)
        result["hinted"][3] -= 1
        result["raw_text"] = "must not cross the worker pipe"
        with self.assertRaises(LabError):
            result_report(result)

    def test_loopback_free_owned_worker_transports_only_bounded_metric_frames(self):
        cases, hints = load_corpus(self.manifest, self.save())
        result = score_pairs(cases, hints, lambda *_: "A neutral fixture.", 2)
        receipt = "\n".join(json.dumps(row) for row in ({"stage":"offline"}, result, {"stage":"complete"}))
        command = [sys.executable, "-I", "-B", "-c", f"import sys; sys.stdin.buffer.read(); print({receipt!r})"]
        with _VocabularyWorker(command, b"{}", str(self.root)) as worker:
            deadline = monotonic() + 4
            self.assertEqual(worker.event(deadline), {"stage":"offline"})
            self.assertEqual(result_report(worker.event(deadline)), result_report(result))
            self.assertEqual(worker.event(deadline), {"stage":"complete"})
            worker.close_natural(deadline)

    def test_native_launch_never_begins_when_consent_or_os_admission_missing(self):
        args = types.SimpleNamespace(consent_approved=False)
        with patch("scripts.asr_vocabulary_bench._require_seatbelt") as check:
            with self.assertRaisesRegex(LabError, "Explicit consent"):
                run_installed(args)
            check.assert_not_called()
        cli = subprocess.run([sys.executable, "-m", "scripts.asr_vocabulary_bench", "--consent-approved",
                              "--corpus", str(self.manifest), "--corpus-sha256", "0" * 64,
                              "--model-dir", str(self.root), "--config-sha256", "0" * 64,
                              "--weights-sha256", "0" * 64],
                             capture_output=True, text=True, timeout=5)
        self.assertEqual(cli.returncode, 2)
        self.assertEqual(cli.stdout, "")
        self.assertNotIn(str(self.root), cli.stderr)

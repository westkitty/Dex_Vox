from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.voice_hardware_smoke import main, summarize
from scripts.voice_release_gate import BadReceipt, synthetic_fixture


def example():
    sid="f"*32
    return [
        {"kind":"session","receipt_version":2,"source":"hardware","session_id":sid,"outcome":"closed",
         "duration_ms":87100,"platform":"Darwin","machine":"arm64","audio_path":"physical",
         "measurement":"web-audio-output-clock"},
        {"kind":"turn","session_id":sid,"turn_id":1,"outcome":"played","elapsed_ms":1900,"mic_to_ear_ms":1700},
        {"kind":"turn","session_id":sid,"turn_id":2,"outcome":"interrupted","elapsed_ms":5900},
    ]


class VoiceHardwareSmokeTests(unittest.TestCase):
    def test_valid_metadata_does_not_claim_physical_or_release_gate(self):
        value=summarize(example())
        self.assertEqual((value["completed_replies"],value["recorded_interruptions"],value["failed_turns"]),(1,1,0))
        self.assertFalse(value["physical_io_independently_verified"])
        self.assertFalse(value["hardware_release_gate_passed"])
        self.assertTrue(value["caption_routing_echo_and_mic_off_require_manual_observation"])
        self.assertNotIn("f"*32,json.dumps(value))
        self.assertNotIn("1700",json.dumps(value))

    def test_failures_and_unmeasured_replies_are_not_hidden(self):
        records=example()
        records[1].pop("mic_to_ear_ms")
        records[1]["outcome"]="played_unmeasured"
        records[2]["outcome"]="failed"
        value=summarize(records)
        self.assertEqual((value["completed_replies"],value["timed_replies"],value["failed_turns"]),(1,0,1))
        self.assertEqual(value["recorded_interruptions"],0)

    def test_synthetic_acoustic_and_legacy_format_cannot_substitute(self):
        with self.assertRaisesRegex(BadReceipt,"not a fixture"):
            summarize(synthetic_fixture())
        for key,bad in (("receipt_version",1),("measurement","acoustic-loopback")):
            records=example()
            records[0][key]=bad
            with self.assertRaisesRegex(BadReceipt,"current production app"):
                summarize(records)

    def test_rejected_contents_are_not_echoed(self):
        records=example()
        records[1]["transcript"]="not-to-be-printed"
        with TemporaryDirectory() as folder:
            path=Path(folder)/"fixture.json"
            path.write_text(json.dumps(records),encoding="utf-8")
            stdout,stderr=StringIO(),StringIO()
            with redirect_stdout(stdout),redirect_stderr(stderr):
                self.assertEqual(main([str(path)]),2)
            self.assertEqual(stdout.getvalue(),"")
            self.assertIn("Invalid timing receipt",stderr.getvalue())
            self.assertNotIn("not-to-be-printed",stderr.getvalue())
            self.assertNotIn(folder,stderr.getvalue())

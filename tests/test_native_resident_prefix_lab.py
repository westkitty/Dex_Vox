import io
import unittest
from unittest.mock import patch
from scripts import native_resident_prefix_lab as native
from scripts import resident_prefix_bench as transport


class NativeResidentBoundaries(unittest.TestCase):
    def test_non_macos_rejects_before_opening_any_input(self):
        class Unopened:
            @property
            def wav_sha256(self):
                raise AssertionError("Did not establish the native lab boundary first.")
        with patch.object(native.lab.platform,"system",return_value="Linux"):
            with self.assertRaisesRegex(native.lab.LabError,"Apple Silicon"):
                native.run_lab(Unopened())

    def test_spanish_known_audio_and_reference_stay_paired(self):
        correct=native.lab.FIXTURE_AUDIO_SHA256["es"]
        reference=native.fixture_spec("es",correct)
        self.assertTrue(native._matches_anchor(["esto","parece","tener"],reference))
        self.assertFalse(native._matches_anchor(["a","blue","folder","is"],reference))
        with self.assertRaisesRegex(native.ResidentError,"exact published"):
            native.fixture_spec("es","0"*64)
        with self.assertRaisesRegex(native.ResidentError,"pinned English or Spanish"):
            native.fixture_spec("auto",correct)

    def test_resident_transport_passes_whole_final_to_injected_decoder(self):
        preview=b"\x01\x02"*24000
        final=preview+b"\x03\x04"*16000
        ids=(b"A"*16,b"B"*16)
        reader=io.BytesIO(transport._frame(b"P"+ids[0]+preview)+transport._frame(b"F"+ids[1]+final))
        writer=io.BytesIO()
        calls=[]
        transport._serve_requests(reader,writer,lambda kind,pcm:calls.append((kind,pcm)) or "fixture")
        self.assertEqual(calls,[(b"P",preview),(b"F",final)])
        self.assertIn(ids[0],writer.getvalue())
        self.assertIn(ids[1],writer.getvalue())

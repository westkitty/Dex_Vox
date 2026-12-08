import hashlib
import struct
import tempfile
import unittest

from cast_desk.server import App
from cast_desk.studio import Problem, Studio, canonical_wav
from cast_desk.take_metrics import WINDOW, measure_take


def wav(samples):
    return canonical_wav(struct.pack("<"+"h"*len(samples),*samples))


class TakeMetrics(unittest.TestCase):
    def test_clip_count_silence_edges_and_short_final_window(self):
        raw=wav([0]*WINDOW+[-32768,32767]+[12000]*(WINDOW-2)+[0]*WINDOW+[0]*17)
        result=measure_take(raw,hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["samples"],3*WINDOW+17)
        self.assertEqual(result["peak_dbfs"],0.0)
        self.assertEqual(result["full_scale_samples"],2)
        self.assertEqual(result["leading_quiet_samples"],WINDOW)
        self.assertEqual(result["trailing_quiet_samples"],WINDOW+17)
        self.assertEqual(result["longest_quiet_samples"],WINDOW+17)
        self.assertEqual(result["quiet_samples"],2*WINDOW+17)

    def test_quiet_audio_is_measured_not_mistaken_for_empty_wav(self):
        raw=wav([5]*(WINDOW+1))
        result=measure_take(raw,hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["quiet_samples"],WINDOW+1)
        self.assertEqual(result["rms_dbfs"],result["peak_dbfs"])
        self.assertLess(result["rms_dbfs"],-50)

    def test_read_only_route_exact_digest_and_immutable_scene(self):
        with tempfile.TemporaryDirectory() as home:
            s=Studio(home)
            scene=s.add_scene("Metrics fixture")["id"]
            line=s.add_line(scene,"codec","Fixture phrase.",0)["lines"][0]["id"]
            raw=wav([4000]*WINDOW)
            take=s.import_take(line,"Fixture phrase.",raw)
            original=s.scene(scene)
            app=App(s)
            try:
                d=hashlib.sha256(raw).hexdigest()
                report=app.routes("/api/take/measure",{"take_id":take,"sha256":d})
                self.assertEqual(report["sha256"],d)
                self.assertEqual(report["peak_dbfs"],-18.27)
                self.assertEqual(report["samples"],WINDOW)
                with self.assertRaisesRegex(Problem,"no longer matches"):
                    app.routes("/api/take/measure",{"take_id":take,"sha256":"a"*64})
                self.assertEqual(s.scene(scene),original)
                self.assertEqual(s.wav(take),raw)
            finally:
                app.close()

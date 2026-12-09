"""Anonymous track activity fixtures only; no microphones, models, or owner audio."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import random
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from cast_desk.diarization_lab import ConsentRequired, EvaluationGate, Segment
from scripts import isolated_track_activity as activity


def samples(seed, power=5000):
    rng=random.Random(seed)
    return [rng.randrange(-power,power) for _ in range(320)]


def write_wav(path, frames, rate=16000):
    with wave.open(str(path),"wb") as writer:
        writer.setparams((1,2,rate,0,"NONE",""))
        flat=sum(frames,[])
        writer.writeframes(struct.pack("<"+"h"*len(flat),*flat))


class IsolatedTrackActivityTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        a,b,c=samples(1),samples(2),samples(3)
        quiet=[0]*320
        write_wav(self.root/"left.wav",[quiet,a,a,quiet,c,quiet,[4500]*320])
        write_wav(self.root/"right.wav",[quiet,quiet,b,b,[-v for v in c],quiet,quiet])
        self.manifest={"version":1,"isolated_tracks":True,"clock_verified":True,
                       "consent":{"P1":True,"P2":True},"tracks":[]}
        for slot,filename in (("S1","left.wav"),("S2","right.wav")):
            self.manifest["tracks"].append({"slot":slot,"file":filename,"sha256":sha256((self.root/filename).read_bytes()).hexdigest(),
                                            "clock_id":"capture7","start_sample":2400,"sample_count":2240})
        self.path=self.root/"manifest.json"

    def seal(self):
        packed=json.dumps(self.manifest).encode()
        self.path.write_bytes(packed)
        return sha256(packed).hexdigest()

    def run_current(self, *, confirmed=True, analyzer=None):
        return (analyzer or activity.ActivityAnalyzer()).run(self.path,self.seal(),confirmed=confirmed)

    def test_detected_activity_preserves_overlap_and_marks_correlated_leak_unknown(self):
        result=self.run_current()
        self.assertEqual(result.duration_ms,140)
        self.assertEqual(result.segments,(Segment(20,60,"S1"),Segment(40,80,"S2"),Segment(80,100,None)))
        self.assertEqual(result.unknown_ms,20)
        self.assertEqual(result.overlap_ms,20)
        self.assertEqual(set(path.name for path in self.root.iterdir()),{"manifest.json","left.wav","right.wav"})
        report=json.dumps(result.wire())
        for private in ("capture7","left.wav","right.wav","2400"):
            self.assertNotIn(private,report)
        self.assertIn("not speech",report)

    def test_ranges_interoperate_with_the_existing_consent_gated_evaluator(self):
        report=self.run_current()
        gate=EvaluationGate(2)
        permit=gate.authorize(enabled=True,decisions={"P1":True,"P2":True})
        scored=gate.score(permit,report.duration_ms,
                          [Segment(20,60,"P1"),Segment(40,80,"P2"),Segment(80,100,"P1")],
                          report.segments)
        self.assertEqual(scored.correct_speaker_ms,80)
        self.assertEqual(scored.reference_overlap_wall_ms,20)
        self.assertEqual(scored.anonymous_hypothesis_wall_ms,20)
        gate.revoke()
        with self.assertRaises(ConsentRequired):
            gate.score(permit,report.duration_ms,[],report.segments)

    def test_possible_delayed_weak_bleed_cannot_get_a_label(self):
        source=samples(9,9000)
        delayed=[0]*16+[-value//14 for value in source[:-16]]
        self.assertEqual(activity._window_labels(source,delayed),{None})
        self.assertEqual(activity._window_labels(source,[0]*320),{"S1"})

    def test_no_audio_read_until_current_confirmation_and_unanimous_consent(self):
        touched=[]
        original=activity._open_pinned
        from contextlib import contextmanager
        @contextmanager
        def trace(path,*args,**kwargs):
            touched.append(Path(path).name)
            with original(path,*args,**kwargs) as opened:
                yield opened
        with patch.object(activity,"_open_pinned",trace):
            with self.assertRaises(ConsentRequired):
                self.run_current(confirmed=False)
            self.assertEqual(touched,[])
            self.manifest["consent"]["P2"]=False
            with self.assertRaises(ConsentRequired):
                self.run_current()
            self.assertEqual(touched,["manifest.json"])

    def test_common_clock_pins_type_and_format_fail_closed(self):
        node=self.manifest["tracks"][1]
        for field,value in (("clock_id","another-clock"),("start_sample",2401),("sample_count",2239),
                            ("sha256","0"*64),("file","../elsewhere.wav"),("start_sample",True)):
            with self.subTest(field=field):
                prior=node[field]
                node[field]=value
                try:
                    with self.assertRaises(activity.ActivityError):
                        self.run_current()
                finally:
                    node[field]=prior
        # Correct bytes and manifest pin cannot compensate for the wrong file sample rate.
        zeros=[[0]*320]*7
        write_wav(self.root/"right.wav",zeros,rate=8000)
        node["sha256"]=sha256((self.root/"right.wav").read_bytes()).hexdigest()
        with self.assertRaisesRegex(activity.ActivityError,"PCM"):
            self.run_current()

    def test_manifest_change_and_revocation_discard_every_result(self):
        sealed=self.seal()
        analyzer=activity.ActivityAnalyzer()
        real=activity._window_labels
        def revoke_after_frame(*args):
            result=real(*args)
            analyzer.revoke()
            return result
        with patch.object(activity,"_window_labels",revoke_after_frame):
            with self.assertRaises(ConsentRequired):
                analyzer.run(self.path,sealed,confirmed=True)
        with self.assertRaises(ConsentRequired):
            analyzer.run(self.path,sealed,confirmed=True)

        analyzer=activity.ActivityAnalyzer()
        def modify(*args):
            self.path.write_bytes(b'{"consent":"withdrawn"}')
            return real(*args)
        with patch.object(activity,"_window_labels",modify):
            with self.assertRaises(activity.ActivityError):
                analyzer.run(self.path,sealed,confirmed=True)

    def test_track_aliases_and_revoked_bad_manifest_pin_do_not_produce_ranges(self):
        sealed=self.seal()
        with self.assertRaises(activity.ActivityError):
            activity.ActivityAnalyzer().run(self.path,"0"*64,confirmed=True)
        self.manifest["tracks"][1]["file"]="linked.wav"
        self.manifest["tracks"][1]["sha256"]=self.manifest["tracks"][0]["sha256"]
        (self.root/"linked.wav").symlink_to(self.root/"left.wav")
        with self.assertRaises(activity.ActivityError):
            self.run_current()

    def test_cli_stdout_is_metadata_only_and_cancel_is_silent(self):
        sealed=self.seal()
        flags=["--manifest",str(self.path),"--manifest-sha256",sealed,"--participants-opted-in"]
        out,err=StringIO(),StringIO()
        with redirect_stdout(out),redirect_stderr(err):
            self.assertEqual(activity.main(flags),0)
        result=json.loads(out.getvalue())
        self.assertEqual(result["segments"][-1],{"start_ms":80,"end_ms":100,"channel":None})
        self.assertFalse(err.getvalue())
        out,err=StringIO(),StringIO()
        with patch.object(activity.ActivityAnalyzer,"run",side_effect=KeyboardInterrupt), \
             redirect_stdout(out),redirect_stderr(err):
            self.assertEqual(activity.main(flags),130)
        self.assertEqual(out.getvalue(),"")
        self.assertNotIn(str(self.path),err.getvalue())


if __name__=="__main__":
    unittest.main()

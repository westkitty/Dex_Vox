import json
import tempfile
import unittest
from cast_desk.studio import Studio, Problem, audio_info, canonical_wav
from cast_desk.timeline import captions

class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s=Studio(self.tmp.name)
        self.scene=self.s.add_scene("Fixture cues")["id"]
        self.first=self.s.add_line(self.scene,"dexgpt","Test one.",125)["lines"][0]["id"]
        self.second=self.s.add_line(self.scene,"codec","Test two.",0)["lines"][1]["id"]

    def test_sample_boundaries_match_actual_wav_and_caption_gaps(self):
        self.s.import_take(self.first,"First <take>.",canonical_wav(b"\x01\x01"*2401))
        self.s.import_take(self.second,"Second & final.",canonical_wav(b"\x02\x02"*4799))
        t=self.s.scene(self.scene)["timing"]
        n,pcm=audio_info(self.s.export(self.scene,t["revision"]))
        self.assertEqual(n,t["total_samples"])
        self.assertEqual(pcm[4802:10802],bytes(6000))
        self.assertEqual([(x["start_sample"],x["end_sample"],x["pause_samples"]) for x in t["cues"]],
                         [(0,2401,3000),(5401,10200,0)])
        self.assertEqual(json.loads(captions(t,"json")),t)
        self.assertIn("00:00:00.225 --> 00:00:00.425",captions(t,"vtt").decode())
        self.assertIn("First &lt;take&gt;.",captions(t,"vtt").decode())
        self.assertIn("00:00:00,225 --> 00:00:00,425",captions(t,"srt").decode())

    def test_retake_changes_caption_text_and_invalidates_stale_export(self):
        original=self.s.import_take(self.first,"Original take.",canonical_wav(b"\x01\x01"*2400))
        self.s.import_take(self.second,"Second.",canonical_wav(b"\x02\x02"*4800))
        before=self.s.scene(self.scene)["timing"]
        self.s.import_take(self.first,"New take.",canonical_wav(b"\x01\x01"*3600))
        after=self.s.scene(self.scene)["timing"]
        self.assertNotEqual(before["revision"],after["revision"])
        with self.assertRaisesRegex(Problem,"Refresh"):
            self.s.export(self.scene,before["revision"])
        self.assertEqual(after["cues"][0]["caption"],"New take.")
        self.s.select(self.first,original)
        self.assertEqual(self.s.scene(self.scene)["timing"],before)

    def test_missing_takes_and_submillisecond_cues_do_not_fake_captions(self):
        with self.assertRaises(Problem):
            captions(self.s.scene(self.scene)["timing"],"vtt")
        self.s.import_take(self.first,"Short.",canonical_wav(b"\x01\x01"))
        self.s.import_take(self.second,"Long.",canonical_wav(b"\x02\x02"*2400))
        t=self.s.scene(self.scene)["timing"]
        self.assertEqual(json.loads(captions(t,"json"))["cues"][0]["end_sample"],1)
        with self.assertRaisesRegex(Problem,"too short"):
            captions(t,"vtt")

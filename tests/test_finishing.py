import tempfile
import unittest
import json
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.request import Request, urlopen
from cast_desk.server import App, Handler
from array import array
from cast_desk.studio import Studio, Problem, canonical_wav, audio_info
from cast_desk.finishing import scene_finish, save_finish


def audio(samples):
    return canonical_wav(array("h", samples).tobytes())


class FinishTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db=Studio(folder.name)
        self.sid=self.db.add_scene("Audio fixture")["id"]
        self.one=self.db.add_line(self.sid,"dexgpt","One.",1)["lines"][0]["id"]
        self.two=self.db.add_line(self.sid,"codec","Two.",0)["lines"][1]["id"]
        self.first=audio([3000]+[1000]*100+[3000])
        self.take=self.db.import_take(self.one,"One.",self.first)
        self.db.import_take(self.two,"Two.",audio([6000]*24))

    def test_trim_fades_gaps_and_captions_share_exact_offsets(self):
        original=self.db.export(self.sid)
        before=self.db.scene(self.sid)["finishing"]["revision"]
        spec={"trim_start":1,"trim_end":1,"fade_in":2,"fade_out":2}
        save_finish(self.db,self.one,self.take,None,spec)
        self.assertEqual(self.db.wav(self.take),self.first)
        self.assertEqual(self.db.export(self.sid),original)
        with self.assertRaisesRegex(Problem,"Refresh"):
            scene_finish(self.db,self.sid,before,False)
        seen=self.db.scene(self.sid)["finishing"]["revision"]
        proof,wav=scene_finish(self.db,self.sid,seen,False)
        n,pcm=audio_info(wav)
        self.assertEqual(n,148)
        values=array("h",pcm)
        self.assertEqual(list(values[:4]),[0,500,1000,1000])
        self.assertEqual(list(values[98:101]),[500,0,0])
        self.assertEqual(list(values[100:124]),[0]*24)
        self.assertEqual([(r["start_sample"],r["end_sample"]) for r in proof["cues"]],[(0,100),(124,148)])
        self.assertEqual(proof["cues"][1]["caption"],"Two.")

    def test_normalization_preserves_relative_level_and_is_reproducible(self):
        rev=self.db.scene(self.sid)["finishing"]["revision"]
        source=self.db.export(self.sid)
        a,w=scene_finish(self.db,self.sid,rev,True)
        b,z=scene_finish(self.db,self.sid,rev,True)
        self.assertEqual((a,w),(b,z))
        self.assertEqual(a["sample_peak"],29203)
        self.assertEqual(a["total_samples"],150)
        self.assertEqual(self.db.export(self.sid),source)

    def test_stale_selected_take_and_invalid_ranges_refused(self):
        good={"trim_start":1,"trim_end":1,"fade_in":0,"fade_out":0}
        save_finish(self.db,self.one,self.take,None,good)
        with self.assertRaisesRegex(Problem,"Refresh"):
            save_finish(self.db,self.one,self.take,None,good)
        bad={**good,"trim_start":True}
        with self.assertRaises(Problem):
            save_finish(self.db,self.one,self.take,good,bad)
        self.db.import_take(self.one,"Changed.",self.first)
        with self.assertRaisesRegex(Problem,"Refresh"):
            save_finish(self.db,self.one,self.take,good,None)
        self.assertNotIn(self.one,self.db.scene(self.sid)["finishing"]["settings"])
        self.db.select(self.one,self.take)
        self.assertEqual(self.db.scene(self.sid)["finishing"]["settings"][self.one],good)

    def test_loopback_save_and_webvtt_match_the_finished_mix(self):
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            # Only the explicit finish route is required; no worker or mic.
            server.app=SimpleNamespace(studio=self.db)
            server.app.routes=lambda path,data: App.routes(server.app,path,data)
            bg=Thread(target=server.serve_forever,daemon=True)
            bg.start()
            try:
                root=f"http://127.0.0.1:{server.server_port}"
                spec={"trim_start":24,"trim_end":0,"fade_in":0,"fade_out":0}
                payload=json.dumps(dict(line_id=self.one,take_id=self.take,expected=None,settings=spec)).encode()
                with urlopen(Request(root+"/api/finish",data=payload,
                                     headers={"Content-Type":"application/json","X-Dex-Vox":"desk"}),timeout=3) as r:
                    response=json.load(r)
                query="?rev="+response["finishing"]["revision"]+"&norm=1"
                target=root+"/finished/"+self.sid+"/"
                with urlopen(target+"json"+query,timeout=3) as r:
                    timing=json.load(r)
                with urlopen(target+"wav"+query,timeout=3) as r:
                    self.assertEqual(audio_info(r.read())[0],timing["total_samples"])
                with urlopen(target+"vtt"+query,timeout=3) as r:
                    self.assertIn("00:00:00.004 --> 00:00:00.005",r.read().decode())
                self.assertEqual(timing["cues"][1]["start_sample"],102)
            finally:
                server.shutdown()
                bg.join(timeout=3)

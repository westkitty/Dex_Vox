import hashlib
import tempfile
import threading
import unittest
from unittest.mock import patch
from cast_desk.studio import Studio, canonical_wav, audio_info, Problem, RATE
from cast_desk.server import App


def tone(speaker, text):
    return canonical_wav((b"\x11\x01" if speaker == "codec" else b"\x21\x02") * (1100 + len(text) * 8))


class CastTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.s=Studio(self.tmp.name,renderer=tone,test_voices=True)
    def tearDown(self):
        self.tmp.cleanup()
    def render(self, lid, text, job, expected=None):
        self.s.start(lid,text,job,expected)
        return self.s.run(job)
    def test_retake_changes_only_one_audio_and_retimes_from_samples(self):
        sid="the-empty-box"
        for l in self.s.scene(sid)["lines"]:
            self.render(l["id"],l["text"],"first-"+l["id"])
        before=self.s.scene(sid)
        first_export=self.s.export(sid)
        self.render("2","A new take, deliberately much shorter.","retake","first-2")
        after=self.s.scene(sid)
        delta=after["lines"][1]["samples"]-before["lines"][1]["samples"]
        self.assertNotEqual(delta,0)
        for i,(old,new) in enumerate(zip(before["lines"],after["lines"])):
            if i!=1:
                self.assertEqual(old["takes"],new["takes"])
                self.assertEqual(old["active"],new["active"])
            self.assertEqual(new["start_sample"],old["start_sample"]+(delta if i>1 else 0))
        self.assertEqual(audio_info(self.s.export(sid))[0],before["samples"]+delta)
        self.s.select("2","first-2")
        self.assertEqual(self.s.export(sid),first_export)
    def test_repeat_request_and_restart(self):
        self.s.start("1","One.","same",None)
        self.assertEqual(self.s.start("1","One.","same",None)["status"],"queued")
        self.assertEqual(Studio(self.tmp.name,test_voices=True).pending(),["same"])
        done=self.s.run("same")
        self.assertEqual(self.s.start("1","One.","same",None),done)
        self.assertEqual(len(self.s.scene("the-empty-box")["lines"][0]["takes"]),1)
        with self.assertRaises(Problem): self.s.start("1","Changed","same",None)
    def test_cancel_during_render_discards_output(self):
        began=threading.Event(); release=threading.Event()
        def slow(a,b): began.set(); release.wait(3);return tone(a,b)
        self.s.renderer=slow;self.s.start("1","Never select this","job",None)
        t=threading.Thread(target=self.s.run,args=("job",));t.start()
        self.assertTrue(began.wait(2))
        self.assertEqual(self.s.cancel("job")["status"],"cancelled")
        release.set();t.join(3)
        self.assertIsNone(self.s.scene("the-empty-box")["lines"][0]["active"])
    def test_two_replacements_cannot_silently_overwrite_selection(self):
        self.s.start("1","A","first",None)
        self.s.start("1","B","second",None)
        self.s.run("first"); self.s.run("second")
        self.assertEqual(self.s.scene("the-empty-box")["lines"][0]["active"],"first")
        self.assertEqual(len(self.s.scene("the-empty-box")["lines"][0]["takes"]),2)
    def test_import_validation_and_scene_isolation(self):
        other=self.s.add_scene("Second Desk")["id"]
        l=self.s.add_line(other,"mabel","Keep the receipt.",0)["lines"][0]["id"]
        with self.assertRaises(Problem): self.s.import_take(l,"Invalid text",b"not a wav")
        take=self.s.import_take(l,"Keep the receipt.",tone("mabel","Keep the receipt."))
        with self.assertRaises(Problem):self.s.select("1",take)
        self.assertEqual(len(self.s.scene("the-empty-box")["lines"]),6)
        self.assertEqual(self.s.scene(other)["lines"][0]["active"],take)
    def test_talk_context_does_not_cross_roles_and_never_reaches_mcp(self):
        payloads=[]
        class Mock:
            def open(self,req,timeout):
                import io,json
                payloads.append(json.loads(req.data))
                return io.BytesIO(b'{"message":{"content":"A safe mock reply."}}')
        with patch("cast_desk.studio.build_opener",return_value=Mock()):
            self.s.turn("session","codec","PRIVATE CODEC TURN!","fake")
            self.s.turn("session","mabel","Test second person.","fake")
            self.s.turn("session","codec","Recall the first.","fake")
        self.assertNotIn("PRIVATE CODEC TURN!",str(payloads[1]))
        self.assertIn("PRIVATE CODEC TURN!",str(payloads[2]))
        app=App(self.s)
        try:
            req={"id":1,"jsonrpc":"2.0","method":"tools/call","params":{"name":"dex_vox_scene_lines","arguments":{"scene_id":"the-empty-box"}}}
            r=app.rpc(req)["result"]["structuredContent"]
            self.assertNotIn("text",str(r));self.assertNotIn("PRIVATE",str(r))
        finally:app.close()


if __name__=="__main__":
    unittest.main()

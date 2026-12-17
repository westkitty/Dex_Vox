import hashlib
import tempfile
import unittest
from cast_desk.studio import Studio, Problem, canonical_wav
from cast_desk.shelf import Shelf, AUDITED
from cast_desk.server import App


class DexFixture:
    voice = canonical_wav(b"\x01\x03" * 7000)
    digest=hashlib.sha256(voice).hexdigest()
    def __init__(self):
        self.profiles={"ready-voice":self.make("ready-voice","Ready Voice",True)}
        self.mutations=[]
        self.rev=AUDITED
        self.stale=False
        self.lose_audition=False
    def make(self,pid,name,approved=False):
        e="qwen3-tts-voice-design"
        return {"id":pid,"name":name,"type":"designed","preferred_engine":e,
                "validation":{"engines":{e:{"ok":True}}},
                "approval":{"state":"approved" if approved else "draft"},
                "readiness":{"ready":approved},"fingerprint":"a"*16,
                "samples":[{"source":"/private/not-for-the-picker"}]}
    def __call__(self,path,body=None,binary=False):
        if body is not None:self.mutations.append(path)
        if path=="/api/version":
            return {"name":"Image_Gen Operator Console","cwd":"/x/operator-console","gitHead":self.rev}
        if path=="/api/voice/profiles":
            if body is not None:
                row=self.make(body["id"],body["name"]);self.profiles[row["id"]]=row;return {"profile":row}
            return {"profiles":list(self.profiles.values())}
        if path=="/api/voice/designer/capabilities":
            return {"engines":[{"id":"qwen3-tts-voice-design","controls":{"voice_description":{"enabled":True}}}]}
        if path.endswith("/auditions"):
            if self.lose_audition:raise Problem("ambiguous")
            return {"round":{"id":"round-a"}}
        if path.endswith("/auditions/round-a"):
            return {"round":{"id":"round-a","status":"complete","candidates":[
                {"id":"candidate-1","clips":[{"artifact_id":"exact.wav","sha256":self.digest}]}]}}
        if path.endswith("/approve"):
            pid=path.split("/")[4];p=self.profiles[pid];p["approval"]["state"]="approved";p["readiness"]["ready"]=True
            return {"profile":p}
        if path.startswith("/api/voice/profiles/"):
            return {"profile":self.profiles.get(path.split("/")[-1])}
        if path=="/api/voice/render":
            return {"job_id":"job-a","engine":body["engine"]}
        if path=="/api/voice/render/job-a":
            return {"job_id":"job-a","status":"COMPLETE","artifact":{"artifact_id":"exact.wav","sha256":self.digest,
                      "meta":{"profile_id":"ready-voice","profile_fingerprint":"a"*16,"engine":"qwen3-tts-voice-design"}}}
        if path=="/api/media/exact.wav/download":
            return self.voice if not self.stale else canonical_wav(b"\x21\x03"*7000)
        raise AssertionError(path)


class ShelfTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.fx=DexFixture()
        self.s=Studio(self.temp.name,test_voices=True)
        self.x=Shelf(self.s,31337,request=self.fx);self.s.shelf=self.x
    def tearDown(self):self.temp.cleanup()
    def test_exact_render_projects_only_ordered_known_phases(self):
        base = self.fx
        phases = iter([
            {"status":"RUNNING", "progress":{"phase":"PRIVATE NOT A PHASE"}},
            {"status":"RUNNING", "progress":{"phase":[]}},
            {"status":"RUNNING", "progress":{"phase":"loading-model"}},
            {"status":"RUNNING", "progress":{"phase":"loading-model"}},
            {"status":"RUNNING", "progress":{"phase":"generating"}},
            {"status":"RUNNING", "progress":{"phase":"loading-model"}},
            {"status":"TRANSFERRING", "progress":{"phase":"generating"}},
        ])
        def request(path,body=None,binary=False):
            row = next(phases, None) if path == "/api/voice/render/job-a" else None
            return {"job_id":"job-a", **row} if row else base(path,body,binary)
        shelf = Shelf(self.s,31337,request=request)
        shelf.bind("codec","ready-voice","a"*16)
        from unittest.mock import patch
        seen=[]
        with patch("cast_desk.shelf.time.sleep"):
            wav=shelf.render("codec","Fixture",shelf.binding("codec"),on_phase=seen.append)
        self.assertEqual(wav,base.voice)
        self.assertEqual(seen,["loading-model","generating","transferring"])

    def test_browser_equivalent_draft_audition_listen_approve_assign(self):
        self.assertNotIn("samples",self.x.library()[0])
        d=self.x.draft("design-op","Fixture Draft",{"accent":"dry English"})
        self.assertEqual(d["approval"],"draft")
        self.assertEqual(self.x.draft("design-op","Fixture Draft",{"accent":"dry English"}),d)
        r=self.x.audition("audition-op",d["id"],"The archive closes when the bell rings.")
        with self.assertRaises(Problem):self.x.approve("approve-op",d["id"],r["round_id"],"candidate-1")
        clip=self.x.candidate(d["id"],r["round_id"],"exact.wav")
        self.assertEqual(self.x.audio(clip["id"]),self.fx.voice)
        ok=self.x.approve("approve-op",d["id"],r["round_id"],"candidate-1")
        self.assertTrue(ok["ready"])
        self.assertEqual(self.x.bind("codec",d["id"],ok["fingerprint"])["id"],d["id"])
        with self.assertRaises(Problem):self.x.bind("tiger",d["id"],ok["fingerprint"])
        self.assertEqual(len(self.fx.mutations),3)
    def test_exact_saved_voice_and_no_fallback_after_change(self):
        self.x.bind("codec","ready-voice","a"*16)
        self.s.start("2","Exact.","use-exact",None)
        self.assertEqual(self.s.run("use-exact")["status"],"complete")
        self.assertEqual(self.s.wav("use-exact"),self.fx.voice)
        self.s.start("2","Must not use the wrong engine.","stale","use-exact")
        self.fx.profiles["ready-voice"]["fingerprint"]="f"*16
        self.assertEqual(self.s.run("stale")["status"],"failed")
        self.assertEqual(self.s.scene("the-empty-box")["lines"][1]["active"],"use-exact")
        self.assertEqual(self.fx.mutations.count("/api/voice/render"),1)

    def test_saved_sample_uses_exact_profile_without_approving_or_assigning(self):
        engine = "qwen3-tts-voice-design"
        voice = self.x.preview_saved_voice("ready-voice", "a"*16, engine)
        self.assertEqual(voice, {
            "id": "ready-voice", "fingerprint": "a"*16, "engine": engine, "wav": self.fx.voice,
        })
        self.assertEqual(self.x.bindings(), {})
        self.assertEqual(self.fx.mutations, ["/api/voice/render"])
        with self.assertRaisesRegex(Problem, "saved voice changed"):
            self.x.preview_saved_voice("ready-voice", "f"*16, engine)
        self.assertEqual(self.fx.mutations, ["/api/voice/render"])

    def test_sample_is_discarded_if_profile_changes_during_render(self):
        def request(path, body=None, binary=False):
            result = self.fx(path, body, binary)
            if path == "/api/media/exact.wav/download":
                self.fx.profiles["ready-voice"]["fingerprint"] = "f"*16
            return result

        engine = "qwen3-tts-voice-design"
        self.x.api = request
        with self.assertRaisesRegex(Problem, "saved voice changed"):
            self.x.preview_saved_voice("ready-voice", "a"*16, engine)
        self.assertEqual(self.x.bindings(), {})
    def test_projector_live_output_uses_exact_owner_reviewed_clone(self):
        from threading import Event
        from cast_desk.live import LiveBackend
        with tempfile.TemporaryDirectory() as home:
            studio=Studio(home)
            studio.shelf=Shelf(studio,31337,request=self.fx)
            backend=LiveBackend(studio,"fixture","/fixture")
            self.fx.profiles["ready-voice"]["type"]="cloned"
            self.fx.profiles["ready-voice"]["approval"]["state"]="draft"
            self.assertEqual(backend.voice_readiness("projector"),{"state":"unassigned"})
            with self.assertRaises(Problem):
                studio.shelf.bind("projector","ready-voice","a"*16)
            studio.shelf.bind("projector","ready-voice","a"*16,reviewed=True)
            self.assertEqual(backend.voice_readiness("projector"),{"state":"ready","name":"Ready Voice","id":"ready-voice","engine":"qwen3-tts-voice-design","fingerprint":"a"*16})
            self.assertEqual(backend.say("projector","Fixture spoken output.",Event(),backend.preflight("projector")),self.fx.voice)
            self.assertEqual(self.fx.mutations,["/api/voice/render"])
            self.assertEqual(backend.voice_readiness("tiger"),{"state":"unassigned"})

    def test_live_distinguishes_voice_service_outage_from_changed_or_missing_pin(self):
        from cast_desk.live import LiveBackend
        from cast_desk.shelf import VoiceServiceUnavailable
        with tempfile.TemporaryDirectory() as home:
            studio=Studio(home)
            studio.shelf=Shelf(studio,31337,request=self.fx)
            studio.shelf.bind_tiger("ready-voice","a"*16,reviewed=True)
            backend=LiveBackend(studio,"fixture","/fixture")
            original=studio.shelf.binding("tiger")
            def outage(*args,**kwargs):
                raise VoiceServiceUnavailable("Service offline.")
            studio.shelf.api=outage
            self.assertEqual(backend.voice_readiness("tiger"),{"state":"unavailable","reason":"voice_service"})
            self.assertEqual(backend.voice_readiness("codec"),{"state":"unassigned"})
            self.assertEqual(studio.shelf.binding("tiger"),original)
            studio.shelf.api=self.fx
            self.fx.profiles["ready-voice"]["fingerprint"]="f"*16
            self.assertEqual(backend.voice_readiness("tiger"),{"state":"unavailable"})
            self.assertEqual(self.fx.mutations,[])

    def test_uncertain_audition_not_duplicated_and_unknown_revision_rejected(self):
        d=self.x.draft("draft","Demo Draft",{"register":"low"})
        self.fx.lose_audition=True
        for _ in range(2):
            with self.assertRaises(Problem):self.x.audition("same",d["id"],"Only one request.")
        self.assertEqual(sum(p.endswith("/auditions") for p in self.fx.mutations),1)
        self.fx.rev="d"*40
        with self.assertRaises(Problem):self.x.library()
    def test_wrong_bytes_and_cross_round_refused(self):
        d=self.x.draft("draft","Demo Draft",{"timbre":"dry"})
        with self.assertRaises(Problem):self.x.candidate(d["id"],"round-a","other.wav")
        self.fx.stale=True
        with self.assertRaises(Problem):self.x.candidate(d["id"],"round-a","exact.wav")
    def test_mcp_tool_discovery_and_design(self):
        app=App(self.s)
        try:
            def rpc(m,p):return app.rpc({"jsonrpc":"2.0","id":1,"method":m,"params":p})["result"]
            names=[x["name"] for x in rpc("tools/list",{})["tools"]]
            self.assertIn("dex_shelf_design",names)
            self.assertNotIn("dex_shelf_approve",names)
            r=rpc("tools/call",{"name":"dex_shelf_design","arguments":{
                "request_id":"write-1","name":"Draft by tool","identity":{"age":"mature"}}})
            self.assertEqual(r["structuredContent"]["approval"],"draft")
        finally:app.close()

if __name__=="__main__":
    unittest.main()

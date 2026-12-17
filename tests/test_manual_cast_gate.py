import tempfile
import unittest
from cast_desk.live import LiveBackend
from cast_desk.server import App
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio, Problem, canonical_wav
from test_voice_shelf import DexFixture

class ManualGate(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.raw=canonical_wav(b"\x17\x03"*4500)
    def tearDown(self): self.tmp.cleanup()

    def test_production_stops_unassigned_live_and_rejects_legacy_take(self):
        old=Studio(self.tmp.name,renderer=lambda *_: self.raw,test_voices=True)
        old.start("2","Earlier audition.", "legacy",None)
        old.run("legacy")
        old.start("2","Queued earlier.","old-queued","legacy")
        s=Studio(self.tmp.name,renderer=lambda *_: self.fail("Must not call fixture renderer."))
        with self.assertRaises(Problem): s.start("2","No substitute.","new","legacy")
        with self.assertRaises(Problem): LiveBackend(s,"installed","/local/path").preflight("codec")
        with self.assertRaises(Problem): s.wav("legacy")
        with self.assertRaises(Problem): s.select("2","legacy")
        self.assertFalse(s.scene("the-empty-box")["lines"][1]["ready"])
        self.assertEqual(s.run("old-queued")["status"],"failed")
        imported=s.import_take("2","A user-selected recording.",self.raw)
        self.assertEqual(s.wav(imported),self.raw)
        self.assertTrue(s.scene("the-empty-box")["lines"][1]["ready"])

    def test_manual_confirmation_then_exact_profile_and_no_agent_approval(self):
        s=Studio(self.tmp.name,renderer=lambda *_: self.fail("Must not call fixture renderer."))
        fx=DexFixture()
        s.shelf=Shelf(s,31337,request=fx)
        with self.assertRaises(Problem): s.shelf.bind("codec","ready-voice","a"*16)
        s.shelf.bind("codec","ready-voice","a"*16,reviewed=True)
        with self.assertRaises(Problem): s.shelf.bind("tiger","ready-voice","a"*16,reviewed=True)
        self.assertTrue(s.voice_binding("codec")["reviewed"])
        s.start("2","Manually reviewed exact voice.","manual",None)
        self.assertEqual(s.run("manual")["status"],"complete")
        self.assertEqual(s.wav("manual"),fx.voice)
        self.assertTrue(s.scene("the-empty-box")["lines"][1]["ready"])
        app=App(s)
        try:
            names={x["name"] for x in app.rpc_tools()}
            self.assertIn("dex_shelf_library",names)
            self.assertNotIn("dex_shelf_design",names)
            self.assertNotIn("dex_shelf_audition",names)
            self.assertNotIn("dex_shelf_bind",names)
        finally:app.close()

    def test_shelf_status_agrees_with_live_preflight(self):
        studio=Studio(self.tmp.name)
        fx=DexFixture()
        studio.shelf=Shelf(studio,31337,request=fx)
        app=App(studio,model="test",whisper="/fixture")
        app.live.backend.ollama=lambda path,*_: {"models":[{"name":"test:latest","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]}
        try:
            status=lambda:app.routes("/api/shelf/library",{})["readiness"]
            self.assertEqual(status(),{})
            studio.shelf.bind("dexgpt","ready-voice","a"*16,True)
            self.assertEqual(status()["dexgpt"],{"state":"ready","name":"Ready Voice"})
            self.assertTrue(app.live.backend.preflight("dexgpt"))
            valid=fx.profiles["ready-voice"]
            for replacement in ({**valid,"fingerprint":"b"*16},
                                {**valid,"preferred_engine":"alternate"},
                                {**valid,"readiness":{"ready":False}},None):
                with self.subTest(replacement=replacement):
                    if replacement is None:
                        fx.profiles.pop("ready-voice")
                    else:
                        fx.profiles["ready-voice"]=replacement
                    self.assertEqual(status()["dexgpt"],{"state":"unavailable"})
                    with self.assertRaises(Problem):
                        app.live.backend.preflight("dexgpt")
        finally:app.close()

    def test_exact_readiness_does_not_trust_stale_catalog(self):
        studio=Studio(self.tmp.name)
        fx=DexFixture()
        detail={}
        def catalog(path,body=None,binary=False):
            return detail if detail and path=="/api/voice/profiles/ready-voice" else fx(path,body,binary)
        studio.shelf=Shelf(studio,31337,request=catalog)
        studio.shelf.bind("dexgpt","ready-voice","a"*16,True)
        app=App(studio,model="test",whisper="/fixture")
        app.live.backend.ollama=lambda path,*_: {"models":[{"name":"test:latest","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]}
        try:
            status=lambda:app.routes("/api/live/voice-readiness",{"speaker":"dexgpt"})
            self.assertEqual(status(),{"state":"ready","name":"Ready Voice","id":"ready-voice","engine":"qwen3-tts-voice-design","fingerprint":"a"*16})
            detail["profile"]={**fx.profiles["ready-voice"],"fingerprint":"b"*16}
            self.assertEqual(app.routes("/api/shelf/library",{})["readiness"]["dexgpt"]["state"],"ready")
            self.assertEqual(status(),{"state":"unavailable"})
            with self.assertRaisesRegex(Problem,"No substitute"):
                app.routes("/api/live/start",{"speaker":"dexgpt"})
            self.assertFalse(app.live.sessions)
            self.assertEqual(fx.mutations,[])
        finally:app.close()

    def test_tiger_never_falls_back_and_owner_route_is_exclusive(self):
        studio=Studio(self.tmp.name,test_voices=True)
        fx=DexFixture();studio.shelf=Shelf(studio,31337,request=fx)
        app=App(studio)
        try:
            with self.assertRaises(Problem):studio.voice_binding("tiger")
            req={"profile_id":"ready-voice","fingerprint":"a"*16,"reviewed":True}
            for approval in (None, False, "true", 1):
                with self.subTest(approval=approval), self.assertRaises(Problem):
                    app.routes("/api/shelf/tiger-bind",{**req,"reviewed":approval})
            self.assertIsNone(studio.shelf.binding("tiger"))
            fx.profiles["ready-voice"]["approval"]["state"]="draft"
            with self.assertRaises(Problem):app.routes("/api/shelf/tiger-bind",req)
            fx.profiles["ready-voice"]["approval"]["state"]="approved"
            app.routes("/api/shelf/tiger-bind",req)
            self.assertEqual(studio.voice_binding("tiger")["profile"],"ready-voice")
            with self.assertRaises(Problem):studio.shelf.bind("codec","ready-voice","a"*16,True)
            self.assertNotIn("dex_shelf_tiger_bind",{x["name"] for x in app.rpc_tools()})
            fx.profiles["ready-voice"]["fingerprint"]="b"*16
            with self.assertRaises(Problem):LiveBackend(studio,"installed","/local").preflight("tiger")
        finally:app.close()

if __name__=="__main__":unittest.main()

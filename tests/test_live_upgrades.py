import tempfile
import time
import unittest
from threading import Event, Thread
from unittest.mock import Mock

from cast_desk.live import IDLE_SECONDS, LiveBackend, LiveDesk
from cast_desk.profiles import ProfileStore
from cast_desk.server import App
from cast_desk.studio import Studio, Problem
from test_live_conversation import Backend, PCM


class LiveUpgrades(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.profiles=ProfileStore(self.dir.name)
        self.b=Backend()
        self.d=LiveDesk(self.b,self.profiles,synthetic=True)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.d.shutdown)

    def wait(self,s,kind):
        previous=0
        limit=time.monotonic()+3
        while time.monotonic()<limit:
            data=s.poll(previous,.08)
            previous=data["cursor"]
            for e in data["events"]:
                if e["type"]==kind:return e
        self.fail("Missing "+kind)

    def test_model_prepare_is_bounded_and_never_overlaps_a_call(self):
        backend=LiveBackend(Mock(),"test:latest",object())
        backend.ollama=Mock(side_effect=lambda path,*a,**kw: (
            {"models":[{"name":"test:latest","digest":"1"*64}]} if path in ("/api/tags","/api/ps") else {"capabilities":["completion"]}))
        desk=LiveDesk(backend)
        self.addCleanup(desk.shutdown)
        self.assertEqual(desk.prepare_model("test")["loaded"],"test:latest")
        backend.ollama.assert_any_call("/api/generate",{
            "model":"test:latest","keep_alive":"90s","stream":False,
            "options":{"num_ctx":2048},
        },timeout=75)
        with self.assertRaisesRegex(Problem,"not installed"):
            desk.prepare_model("not-on-this-mac")
        token=desk.start("dexgpt",text_only=True)["session"]
        with self.assertRaisesRegex(Problem,"End the current conversation"):
            desk.prepare_model()
        desk.close(token)
        entered,release=Event(),Event()
        def hold(_selected, _digest):
            entered.set()
            release.wait(2)
        backend.warm=hold
        worker=Thread(target=desk.prepare_model)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaisesRegex(Problem,"already loading"):
                desk.prepare_model()
            with self.assertRaisesRegex(Problem,"still loading"):
                desk.start("dexgpt",text_only=True)
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(desk.preparing)

    def test_hold_blocks_new_input_and_keeps_acknowledged_context(self):
        s=self.d.get(self.d.start("codec")["session"])
        turn=s.submit(PCM)["turn"]
        reply=self.wait(s,"drained")
        self.assertTrue(s.ack(turn,reply["samples"])["heard"])
        paused=s.hold()
        self.assertTrue(paused["held"])
        self.assertGreater(paused["turn"],turn)
        self.assertEqual(s.hold(),paused)
        with self.assertRaisesRegex(Problem,"Resume"):
            s.submit(PCM)
        with self.assertRaisesRegex(Problem,"Resume"):
            s.submit_text("Not while held.")
        self.assertEqual(len(s.heard),1)
        self.assertEqual(s.resume(),{"turn":paused["turn"],"held":False})
        self.assertEqual(len(s.heard),1)

    def test_resume_refuses_a_changed_voice_without_leaving_hold(self):
        from cast_desk.live import LiveSession, VoiceNotReady
        studio=Mock()
        studio.voice_binding.return_value={"profile":"new"}
        backend=LiveBackend(studio,"test:latest","/fixture")
        s=LiveSession("tiger",backend,pinned_voice={"profile":"old"})
        self.addCleanup(s.close)
        s.hold()
        with self.assertRaises(VoiceNotReady):
            s.resume()
        self.assertTrue(s.held)

    def test_text_fallback_keeps_only_acknowledged_turns_on_same_character(self):
        sid=self.d.start("codec")["session"]
        s=self.d.get(sid);turn=s.submit(PCM)["turn"]
        self.wait(s,"drained")
        self.assertTrue(s.active)
        self.assertTrue(s.ack(turn,48000)["heard"])
        self.assertTrue(s.ack(turn,48000)["heard"])
        self.assertEqual(len(s.heard),1)
        self.assertFalse(s.active)
        s.transcript_mode()
        with self.assertRaises(Problem):
            s.submit(PCM)
        s.last_turn_mono=None
        s.submit_text("New line after microphone off.")
        reply=self.wait(s,"transcript")
        self.assertEqual(reply["input"],"New line after microphone off.")
        self.assertEqual(len(self.b.inputs[-1]),4)
        self.assertTrue(self.d.close(sid)["closed"])

    def test_binding_mismatch_never_renders_another_voice(self):
        studio=Mock()
        backend=LiveBackend(studio,"installed",object())
        bound={"profile":"vp-1","fingerprint":"first","engine":"engine"}
        studio.voice_binding.return_value=bound
        self.assertEqual(backend.preflight("codec"),bound)
        studio.voice_binding.return_value={**bound,"fingerprint":"changed"}
        with self.assertRaisesRegex(Problem,"voice changed"):
            backend.say("codec","A new line.",Event(),pinned=bound)
        studio.shelf.render.assert_not_called()
        studio.renderer.assert_not_called()

    def test_no_history_excludes_recap_and_heard_turns(self):
        r=self.profiles.save_recap("codec","Fixture note","Secret fixture marker.")
        s=self.d.get(self.d.start("codec",recap_id=r["id"],no_history=True,text_only=True)["session"])
        s.submit_text("Fresh conversation.")
        self.wait(s,"transcript")
        self.assertFalse(s.heard)
        self.assertNotIn("Secret fixture marker",str(self.b.inputs))
        self.assertIn("Fresh conversation.",str(self.b.inputs))

    def test_receipt_has_timing_but_no_transcript_or_token(self):
        sid=self.d.start("codec")["session"]
        s=self.d.get(sid);turn=s.submit(PCM)["turn"]
        self.wait(s,"drained")
        with self.assertRaises(Problem):
            s.measure(turn,1200)
        self.assertTrue(s.ack(turn,48000)["heard"])
        with self.assertRaises(Problem):
            s.measure(turn,1200,{"private_words":8})
        with self.assertRaises(Problem):
            s.measure(turn,1200,{"browser_first_decode_ms":True})
        s.measure(turn,1200,{"browser_first_decode_ms":4,"browser_first_audio_poll_ms":9})
        timing=s.diagnostics()["timings"][-1]
        for k in ("worker_wait_ms","asr_ms","first_model_delta_ms","first_synthesis_ms","first_buffer_ms"):
            self.assertIsInstance(timing[k],int)
        self.assertEqual(timing["browser_first_decode_ms"],4)
        self.assertEqual(timing["browser_first_audio_poll_ms"],9)
        s.measure(turn,20)
        receipt=self.d.close(sid)["receipt"]
        self.assertEqual(receipt[0]["source"],"synthetic")
        self.assertEqual(receipt[1]["mic_to_ear_ms"],1200)
        self.assertGreaterEqual(receipt[1]["elapsed_ms"],0)
        self.assertNotIn(sid,str(receipt))
        self.assertNotIn("Synthetic witness phrase",str(receipt))

    def test_idle_expiry_without_poll_renewing_keepalive(self):
        sid=self.d.start("codec")["session"]
        s=self.d.get(sid);s.last_use-=IDLE_SECONDS+1
        s.poll(0,0)
        self.d.reap()
        with self.assertRaises(Problem):self.d.get(sid)

    def test_selected_model_must_be_installed_and_loaded_distinct(self):
        backend=LiveBackend(None,"configured",None)
        backend.ollama=Mock(side_effect=lambda path,*a,**k: {"models":[{"name":"configured:latest","digest":"1"*64},{"name":"second:q4","digest":"2"*64}]} if path=="/api/tags" else {"models":[{"name":"second:q4"}]})
        self.assertEqual(backend.selected_model(),"configured:latest")
        self.assertFalse(backend.loaded("configured:latest"))
        self.assertTrue(backend.loaded("second:q4"))
        with self.assertRaises(Problem):backend.selected_model("remote:new")

    def test_profile_data_deletion_does_not_delete_other_characters_or_scenes(self):
        studio=Studio(self.dir.name)
        app=App(studio);self.addCleanup(app.close)
        with studio.connect() as db:
            db.execute("INSERT INTO talk(session,speaker,user,reply) VALUES('one','codec','u','a'),('one','mabel','u','a')")
        app.routes("/api/profile/save-recap",{"speaker":"codec","name":"Test","text":"Private."})
        data=app.routes("/api/profile/export",{"speaker":"codec"})
        self.assertEqual(len(data["legacy_text_talk"]),1)
        self.assertEqual(len(data["recaps"]),1)
        app.routes("/api/profile/delete",{"speaker":"codec"})
        self.assertEqual(len(app.routes("/api/profile/export",{"speaker":"codec"})["legacy_text_talk"]),0)
        self.assertEqual(len(app.routes("/api/profile/export",{"speaker":"mabel"})["legacy_text_talk"]),1)
        self.assertTrue(studio.scenes())

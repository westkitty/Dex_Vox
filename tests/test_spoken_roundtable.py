from hashlib import sha256
from threading import Event, Thread
from time import monotonic, sleep
import tempfile
import unittest

from cast_desk.shelf import AUDITED, Shelf
from cast_desk.spoken_roundtable import SpokenRoundtable
from cast_desk.studio import Problem, Studio, canonical_wav


class FixtureTransport:
    """Runs the actual Shelf approval, fingerprint and WAV receipt methods."""
    engine = "qwen3-tts-voice-design"

    def __init__(self):
        self.profiles = {}
        self.wav = {}
        for name,key in (("fixture-codec","a"),("fixture-projector","b"),("fixture-mabel","c")):
            self.profiles[name] = {"id":name,"name":name,"type":"designed","fingerprint":key*16,
                                   "preferred_engine":self.engine,"approval":{"state":"approved"},
                                   "validation":{"engines":{self.engine:{"ok":True}}},"readiness":{"ready":True}}
            self.wav[name] = canonical_wav({"a":b"\x01\x02","b":b"\x04\x02","c":b"\x01\x04"}[key]*4800)
        self.submitted = []
        self.mislabel = False
        self.stall_render = None
        self.stall_readiness = None
        self.entered = Event()

    def __call__(self,path,body=None,*,binary=False):
        if path=="/api/version":
            return {"name":"Image_Gen Operator Console","cwd":"/fixture/operator-console","gitHead":AUDITED}
        if path.startswith("/api/voice/profiles/"):
            if self.stall_readiness:
                self.entered.set()
                self.stall_readiness.wait(2)
            return {"profile":self.profiles[path.rsplit("/",1)[-1]]}
        if path=="/api/voice/render":
            self.submitted.append(body)
            if self.stall_render:
                self.entered.set()
                self.stall_render.wait(2)
            return {"job_id":body["profile_id"],"engine":self.engine}
        if path.startswith("/api/voice/render/"):
            who=path.rsplit("/",1)[-1]
            return {"job_id":who,"status":"COMPLETE","artifact":{"artifact_id":who+".wav",
                     "sha256":sha256(self.wav[who]).hexdigest(),"meta":{"profile_id":who,
                     "profile_fingerprint":"0"*16 if self.mislabel else self.profiles[who]["fingerprint"],"engine":self.engine}}}
        if path.startswith("/api/media/") and binary:
            return self.wav[path.split("/")[-2].removesuffix(".wav")]
        raise AssertionError(path)


class SpokenRoundtableTest(unittest.TestCase):
    def setUp(self):
        home=tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.studio=Studio(home.name)
        self.fx=FixtureTransport()
        self.studio.shelf=Shelf(self.studio,21345,request=self.fx)
        self.order=["codec","projector"]
        for speaker in self.order:
            name="fixture-"+speaker
            self.studio.shelf.bind(speaker,name,self.fx.profiles[name]["fingerprint"],True)
        # The production code never calls this path; it is forbidden even in this fixture.
        def forbidden(*_):
            raise AssertionError("A fallback voice was invoked.")
        self.studio.renderer=forbidden

    def open(self):
        bench=SpokenRoundtable(self.studio,self.order,turns=2)
        self.addCleanup(bench.close)
        return bench

    def expect(self,bench,want):
        deadline=monotonic()+2
        while monotonic()<deadline:
            if bench.state()["state"]==want:
                return
            sleep(.005)
        self.fail(f"Expected {want}, got {bench.state()}")

    def test_optional_third_voice_is_checked_and_reached_before_repeat(self):
        order=[*self.order,"mabel"]
        with self.assertRaises(Problem):
            SpokenRoundtable(self.studio,order,turns=3)
        p=self.fx.profiles["fixture-mabel"]
        self.studio.shelf.bind("mabel",p["id"],p["fingerprint"],True)
        with self.assertRaises(Problem):
            SpokenRoundtable(self.studio,order,turns=2)
        with self.assertRaises(Problem):
            SpokenRoundtable(self.studio,["codec","mabel","mabel"],turns=3)
        duplicate=self.fx.profiles["fixture-codec"]
        self.studio.shelf.bind("mabel",duplicate["id"],duplicate["fingerprint"],True)
        with self.assertRaises(Problem):
            SpokenRoundtable(self.studio,order,turns=3)
        self.studio.shelf.bind("mabel",p["id"],p["fingerprint"],True)
        bench=SpokenRoundtable(self.studio,order,turns=4)
        self.addCleanup(bench.close)
        for who in [*order,"codec"]:
            self.assertEqual(bench.state()["next"],who)
            token=bench.start(who,"One explicit cue.")
            self.expect(bench,"ready")
            offer=bench.claim(token)
            self.assertEqual(offer.speaker,who)
            self.assertEqual(offer.wav,self.fx.wav["fixture-"+who])
            self.assertTrue(bench.acknowledge_output(token,offer.samples,offer.sha256))
        self.assertEqual(bench.state(),{"state":"complete","next":None,"busy":False,"played":4})

    def test_exact_distinct_receipts_require_single_current_output_and_manual_next(self):
        bench=self.open()
        self.assertEqual(self.fx.submitted,[])
        with self.assertRaises(Problem):
            bench.start("projector","Not that speaker yet.")
        one=bench.start("codec","One explicit fixture cue.")
        self.expect(bench,"ready")
        with self.assertRaises(Problem):
            bench.start("projector","No overlapping output.")
        offer=bench.claim(one)
        self.assertEqual((offer.speaker,offer.samples),("codec",4800))
        self.assertEqual(offer.wav,self.fx.wav["fixture-codec"])
        self.assertFalse(offer.stopped.is_set())
        with self.assertRaises(Problem):
            bench.claim(one)
        self.assertFalse(bench.acknowledge_output(one,offer.samples,"0"*64))
        self.assertTrue(bench.acknowledge_output(one,offer.samples,offer.sha256))
        self.assertFalse(bench.acknowledge_output(one,offer.samples,offer.sha256))
        self.assertEqual(len(self.fx.submitted),1,"Acknowledgement must not start another speaker automatically.")
        two=bench.start("projector","Only this next cue.")
        self.expect(bench,"ready")
        second=bench.claim(two)
        self.assertEqual(second.wav,self.fx.wav["fixture-projector"])
        self.assertTrue(bench.acknowledge_output(two,second.samples,second.sha256))
        self.assertEqual(bench.state(),{"state":"complete","next":None,"busy":False,"played":2})
        self.assertEqual([(p["profile_id"],p["save_prompts"]) for p in self.fx.submitted],
                         [("fixture-codec",False),("fixture-projector",False)])
        with self.assertRaises(Problem):
            bench.start("codec","Past the owner-selected cap.")

    def test_fails_admission_for_missing_draft_and_mismatched_binding(self):
        profile=self.fx.profiles["fixture-projector"]
        profile["approval"]["state"]="draft"
        with self.assertRaisesRegex(Problem,"approved upstream"):
            self.open()
        profile["approval"]["state"]="approved"
        profile["fingerprint"]="e"*16
        with self.assertRaisesRegex(Problem,"changed"):
            self.open()
        profile["fingerprint"]="b"*16
        with self.studio.connect() as connection:
            connection.execute("UPDATE shelf_binding SET reviewed=0 WHERE speaker='projector'")
        with self.assertRaisesRegex(Problem,"listened-to"):
            self.open()
        self.assertEqual(self.fx.submitted,[])

    def test_other_speaker_stale_blocks_render_and_ready_offer_is_rechecked(self):
        bench=self.open()
        changed=self.fx.profiles["fixture-projector"]
        changed["readiness"]["ready"]=False
        refused=bench.start("codec","Other speaker, currently unavailable.")
        self.expect(bench,"refused")
        self.assertFalse(self.fx.submitted)
        with self.assertRaises(Problem):
            bench.claim(refused)
        changed["readiness"]["ready"]=True
        ready=bench.start("codec","Now ready for the fixture.")
        self.expect(bench,"ready")
        changed["fingerprint"]="f"*16
        with self.assertRaisesRegex(Problem,"before playback"):
            bench.claim(ready)
        self.assertEqual(bench.state()["played"],0)

    def test_wrong_wav_identity_never_plays_and_no_second_render_or_fallback(self):
        bench=self.open()
        self.fx.mislabel=True
        turn=bench.start("codec","Ask for the exact fixture voice.")
        self.expect(bench,"refused")
        self.assertEqual(len(self.fx.submitted),1)
        with self.assertRaises(Problem):
            bench.claim(turn)

    def test_interrupt_with_late_renderer_and_output_drain_gates(self):
        bench=self.open()
        render=self.fx.stall_render=Event()
        self.addCleanup(render.set)
        interrupted=bench.start("codec","Interrupted while the local engine is busy.")
        self.assertTrue(self.fx.entered.wait(1))
        self.assertEqual(bench.interrupt(),interrupted)
        self.assertEqual(bench.state()["state"],"draining")
        self.assertFalse(bench.acknowledge_stopped_output(interrupted))
        with self.assertRaises(Problem):
            bench.start("codec","Do not start inside old engine work.")
        render.set()
        self.expect(bench,"interrupted")

        next_turn=bench.start("codec","Next, manually retried cue.")
        self.expect(bench,"ready")
        offer=bench.claim(next_turn)
        self.assertNotEqual(next_turn,interrupted)
        self.assertEqual(bench.interrupt(),next_turn)
        self.assertTrue(offer.stopped.wait(0))
        self.assertFalse(bench.acknowledge_output(next_turn,offer.samples,offer.sha256))
        self.assertFalse(bench.acknowledge_stopped_output(interrupted))
        self.assertEqual(bench.state()["next"],"codec")
        with self.assertRaises(Problem):
            bench.start("codec","Wait until the player confirms old output is gone.")
        self.assertTrue(bench.acknowledge_stopped_output(next_turn))
        self.assertFalse(bench.acknowledge_stopped_output(next_turn))
        self.expect(bench,"interrupted")

    def test_close_during_claim_drops_already_rendered_audio(self):
        bench=self.open()
        turn=bench.start("codec","Checked before it can leave the lane.")
        self.expect(bench,"ready")
        barrier=self.fx.stall_readiness=Event()
        self.addCleanup(barrier.set)
        outcome=[]
        def claim():
            try:
                outcome.append(bench.claim(turn))
            except Problem:
                outcome.append("refused")
        claimant=Thread(target=claim)
        claimant.start()
        try:
            self.assertTrue(self.fx.entered.wait(1))
            bench.close()
            self.assertEqual(bench.state()["state"],"draining")
        finally:
            barrier.set()
            claimant.join(1)
        self.assertEqual(outcome,["refused"])
        self.expect(bench,"closed")
        self.assertFalse(bench.acknowledge_stopped_output(turn))
        with self.assertRaises(Problem):
            bench.start("codec","Closed should never restart.")

import base64
import threading
import time
import unittest
from cast_desk.live import LiveDesk, MIC_RATE, sentences
from cast_desk.studio import canonical_wav, Problem, audio_info

PCM=b"\x01\x15" * MIC_RATE
FAKE_WAV=canonical_wav(b"\x02\x04" * 24000)

class Backend:
    def __init__(self):
        self.inputs=[]
        self.barrier=None
        self.seen=threading.Event()
    def preflight(self,speaker):
        if speaker not in ("codec","mabel"):raise Problem("No such character.")
    def hear(self,pcm,stop):return "Synthetic witness phrase."
    def say(self,character,text,stop):
        self.seen.set()
        if self.barrier:self.barrier.wait(2)
        return FAKE_WAV
    def generate(self,messages,stop):
        self.inputs.append(messages)
        yield "The first reply was delivered. "
        yield "The second reply was delivered."

class TestConversation(unittest.TestCase):
    def setUp(self):
        self.backend=Backend();self.desk=LiveDesk(self.backend)
        self.sid=self.desk.start("codec")["session"]
        self.session=self.desk.get(self.sid)
    def tearDown(self):
        self.desk.close(self.sid)
    def wait_for(self,s,kind):
        known=[];cursor=0;deadline=time.monotonic()+4
        while time.monotonic()<deadline:
            r=s.poll(cursor,.12);cursor=r["cursor"];known+=r["events"]
            if any(x["type"]==kind for x in known):return known
        self.fail(str(known))
    def test_stream_audio_then_ack_and_history_never_crosses_cast(self):
        g=self.session.submit(PCM)["turn"]
        events=self.wait_for(self.session,"drained")
        audio=[e for e in events if e["type"]=="audio"]
        self.assertEqual(len(audio),2)
        self.assertEqual(sum(audio_info(base64.b64decode(e["wav"]))[0] for e in audio),48000)
        self.assertFalse(self.session.ack(g,47999)["heard"])
        self.assertTrue(self.session.ack(g,48000)["heard"])
        self.assertEqual(len(self.session.heard),1)
        mid=self.desk.start("mabel")["session"]
        try:
            m=self.desk.get(mid);m.submit(PCM);self.wait_for(m,"drained")
            self.assertEqual(len(self.backend.inputs[-1]),2)
            self.assertNotIn("first reply",str(self.backend.inputs[-1]))
        finally:self.desk.close(mid)
    def test_interrupt_drops_in_flight_reply_and_rejects_old_ack(self):
        self.backend.barrier=threading.Event()
        g=self.session.submit(PCM)["turn"]
        self.assertTrue(self.backend.seen.wait(2))
        self.assertGreater(self.session.interrupt()["turn"],g)
        self.backend.barrier.set();self.session.future.result(2)
        pol=self.session.poll(0,0)
        self.assertFalse(pol["events"])
        self.assertFalse(self.session.ack(g,48000)["heard"])
    def test_not_heard_has_no_effect_on_next_model_context(self):
        self.session.submit(PCM);self.wait_for(self.session,"drained")
        self.assertEqual(list(self.session.heard),[])
        time.sleep(.35)
        self.session.submit(PCM);self.wait_for(self.session,"drained")
        self.assertEqual(len(self.backend.inputs[-1]),2)
    def test_interrupt_releases_a_backpressured_audio_producer(self):
        s=self.session
        generation=s.interrupt()["turn"]
        for _ in range(6):
            s._event("audio",generation,samples=1,wav="AA==",first_ms=None)
        ready=threading.Event()
        def produce():
            ready.set()
            s._event("audio",generation,samples=1,wav="AA==",first_ms=None)
        worker=threading.Thread(target=produce,daemon=True)
        worker.start()
        self.assertTrue(ready.wait(1))
        self.assertEqual(len(s.events),6)
        boundary=s.interrupt()["turn"]
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertGreater(boundary,generation)
        self.assertEqual(s.poll(0,0)["events"],[])
        self.assertFalse(s.ack(generation,6)["heard"])

    def test_first_turn_does_not_depend_on_system_clock_epoch(self):
        from unittest.mock import patch
        with patch("cast_desk.live.time.monotonic",return_value=.01):
            self.assertGreater(self.session.submit(PCM)["turn"],0)
            with self.assertRaisesRegex(Problem,"Wait a moment"):
                self.session.submit(PCM)

    def test_gated_pcm_and_explicit_close(self):
        with self.assertRaises(Problem):self.session.submit(b"no")
        with self.assertRaises(Problem):self.session.poll(100,0)
        self.desk.close(self.sid)
        with self.assertRaises(Problem):self.desk.get(self.sid)
    def test_segmenter_finishes_tail(self):
        self.assertEqual(list(sentences(["I heard it all this time."," That's the whole record."],threading.Event())),
                         ["I heard it all this time.","That's the whole record."])

if __name__=="__main__":
    unittest.main()

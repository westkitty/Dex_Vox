import json
import time
import unittest

from cast_desk.live import LiveSession
from cast_desk.live_events import VoiceEvent, replay, MAX_TRACE
from cast_desk.studio import canonical_wav


class FixtureBackend:
    def hear(self, pcm, stop):
        return "PRIVATE USER SPEECH"

    def generate(self, messages, stop):
        yield "PRIVATE MODEL REPLY."

    def say(self, character, text, stop):
        return canonical_wav(b"\x01\x02"*2400)


class EventTest(unittest.TestCase):
    def test_wire_envelope_preserves_payload_and_redacts_fixture_only(self):
        f=VoiceEvent.make("opaque-correlation",1,2,"transcript",
                          {"input":"PRIVATE","reply":"MORE PRIVATE"})
        self.assertEqual(f.wire(),{"event_version":1,"session_id":"opaque-correlation",
                                   "turn":1,"seq":2,"type":"transcript",
                                   "input":"PRIVATE","reply":"MORE PRIVATE"})
        self.assertEqual(f.redacted(),("transcript",1,0))
        for kind,payload in [("audio",{"wav":"x","samples":True,"first_ms":None}),
                             ("thinking",{"surprise":True}),("invalid",{}),
                             ("drained",{"samples":0})]:
            with self.assertRaises((ValueError,TypeError)):
                VoiceEvent.make("id",1,1,kind,payload)

    def test_real_pipeline_fixture_can_replay_interrupt_before_ack(self):
        s=LiveSession("codec",FixtureBackend(),synthetic=True,capture_events=True)
        gen=s.submit_text("PRIVATE INPUT")["turn"]
        s.future.result(timeout=2)
        frames=s.poll(0,0)["events"]
        self.assertEqual([x["type"] for x in frames],["thinking","audio","drained"])
        self.assertEqual([x["seq"] for x in frames],[1,2,3])
        self.assertTrue(all(x["event_version"]==1 and x["session_id"]==s.receipt_id for x in frames))
        self.assertEqual(replay(s.redacted_fixture())["pending"],2400)
        interrupt=s.interrupt()["turn"]
        self.assertFalse(s.ack(gen,2400)["heard"])
        tape=s.redacted_fixture()+ (("ack",gen,2400),("audio",gen,14))
        self.assertEqual(replay(tape)["dropped"],2)
        self.assertEqual(replay(tape)["heard"],[])
        self.assertEqual(replay(tape)["turn"],interrupt)
        self.assertNotIn("PRIVATE",json.dumps(tape))
        s.close()
        self.assertTrue(replay(s.redacted_fixture())["closed"])
        self.assertTrue(all("events" not in row for row in s.receipt()))

    def test_short_turn_does_not_play_runaway_voice_and_can_recover(self):
        class RunawayThenNormal(FixtureBackend):
            def __init__(self):
                self.calls = 0

            def say(self, character, text, stop):
                self.calls += 1
                return canonical_wav(b"\x01\x02" * (1246080 if self.calls == 1 else 2400))

        backend = RunawayThenNormal()
        s = LiveSession("codec", backend, synthetic=True)
        try:
            first = s.submit_text("First private input")["turn"]
            s.future.result(timeout=2)
            poll = s.poll(0, 0)
            self.assertEqual([e["type"] for e in poll["events"]], ["thinking", "error"])
            self.assertIn("unusually long", poll["events"][-1]["detail"])
            self.assertFalse(s.ack(first, 1246080)["heard"])

            time.sleep(.35)  # Respect the ordinary anti-repeat gate.
            second = s.submit_text("Second private input")["turn"]
            s.future.result(timeout=2)
            self.assertEqual([e["type"] for e in s.poll(poll["cursor"], 0)["events"]],
                             ["thinking", "audio", "drained"])
            self.assertTrue(s.ack(second, 2400)["heard"])
            self.assertEqual(backend.calls, 2)
        finally:
            s.close()

    def test_replay_accepts_only_one_matching_ack(self):
        records=[("advance",1,0),("thinking",1,0),("audio",1,40),("drained",1,40),
                 ("ack",1,39),("ack",1,40),("ack",1,40)]
        a=replay(records)
        self.assertEqual(a["heard"],[1])
        self.assertEqual(replay(json.loads(json.dumps(records))),a)
        for bad in ([("advance",2,0)], [("text",1,0)], [("advance",1,False)], records * MAX_TRACE):
            with self.assertRaises(ValueError):
                replay(bad)
        with self.assertRaises(ValueError):
            LiveSession("codec",FixtureBackend(),capture_events=True)

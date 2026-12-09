"""Real localhost HTTP/session fixture; only synthetic recognizers and PCM."""
import base64
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from threading import Event
from time import monotonic, sleep
import tempfile
import unittest
from unittest.mock import Mock

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.incremental_asr import FRAME_BYTES
from cast_desk.live import LiveBackend
from cast_desk.server import App
from cast_desk.studio import Studio, canonical_wav
from test_mcp_permissions import broker


FRAME=b"\x01\x00"*(FRAME_BYTES//2)
MEDIA=canonical_wav(bytes(3200))


class CaptionTransportFixture(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(tempfile.TemporaryDirectory())
        self.studio=Studio(root,test_voices=True,renderer=Mock(return_value=MEDIA))
        self.app=App(self.studio,model="fixture",whisper="/exact-fixture")
        self.addCleanup(self.app.close)
        self.prefix_recognizer=Mock(return_value="Tentative marker.")
        self.recognizer=Mock(return_value="Fresh final marker.")
        self.model=Mock(side_effect=lambda *_:iter(["Edited fixture accepted."]))
        ports=LiveEnginePorts(self.recognizer,self.model,Mock())
        self.backend=LiveBackend(self.studio,"fixture","/exact-fixture",engines=ports,
                                 prefix_recognizer=self.prefix_recognizer)
        self.backend.ollama=Mock(side_effect=lambda path,*_:
            {"models":[{"name":"fixture:latest","digest":"d"*64}]} if path=="/api/tags"
            else {"capabilities":["completion"]})
        self.app.live.backend=self.backend
        self.port=self.enterContext(broker(self.app))

    def call(self,action,data=None,*,headers=None,expected=200):
        path="/api/cast" if action=="cast" else "/api/live/"+action
        conn=HTTPConnection("127.0.0.1",self.port,timeout=3)
        try:
            conn.request("GET" if data is None else "POST",path,None if data is None else json.dumps(data),{
                "Content-Type":"application/json","X-Dex-Vox":"desk",**(headers or {})})
            response=conn.getresponse()
            self.assertEqual(response.getheader("Cache-Control"),"no-store")
            value=json.loads(response.read())
            self.assertEqual(response.status,expected,value)
            return value
        finally:
            conn.close()

    def start(self,**args):
        return self.call("start",{"speaker":"dexgpt",**args})["session"]

    def begin(self,session,turn=0):
        result=self.call("caption-begin",{"session":session,"turn":turn})
        self.assertEqual(result["turn"],turn)
        self.assertEqual(result["frame_bytes"],FRAME_BYTES)
        return {"session":session,"turn":turn,"capture":result["capture"]}

    def append(self,scope,offset,frames=15,**kwargs):
        return self.call("caption-append",{**scope,"offset":offset,"pcm":base64.b64encode(FRAME*frames).decode()},**kwargs)

    def push(self,scope,total=75,offset=0):
        for start in range(offset,total,15):
            response=self.append(scope,start,min(15,total-start))
            self.assertEqual(response["offset"],min(start+15,total))

    def eventually(self,fn):
        deadline=monotonic()+2
        while monotonic()<deadline:
            result=fn()
            if result:return result
            sleep(.01)
        self.fail("Expected fixture state did not arrive.")

    def test_capability_off_by_default_requires_local_owned_private_voice_session(self):
        self.assertTrue(self.call("cast")["caption_preview_available"])
        plain=self.start()
        self.call("caption-begin",{"session":plain,"turn":0},expected=400)
        self.call("start",{"speaker":"dexgpt","caption_preview":True},expected=400)
        self.call("start",{"speaker":"dexgpt","caption_preview":True,"no_history":True,"text_only":True},expected=400)
        self.call("start",{"speaker":"tiger","caption_preview":True,"no_history":True},expected=409)
        private=self.start(caption_preview=True,no_history=True)
        self.call("caption-begin",{"session":private,"turn":0},headers={"Origin":"https://example.invalid"},expected=403)
        self.call("caption-begin",{"session":private,"turn":0},headers={"X-Dex-Vox":"other"},expected=403)
        self.call("caption-begin",{"session":"unknown","turn":0},expected=400)
        self.app.live.synthetic=False
        self.assertFalse(self.call("cast")["caption_preview_available"])
        self.call("start",{"speaker":"dexgpt","caption_preview":True,"no_history":True},expected=400)
        self.app.live.synthetic=True
        self.backend._prefix_recognizer=None
        self.assertFalse(self.call("cast")["caption_preview_available"])
        self.call("start",{"speaker":"dexgpt","caption_preview":True,"no_history":True},expected=400)
        self.prefix_recognizer.assert_not_called()
        self.recognizer.assert_not_called()

    def test_preview_is_ephemeral_and_only_delivered_fresh_final_review_can_reply(self):
        with self.studio.connect() as db:baseline=tuple(db.iterdump())
        session=self.start(caption_preview=True,no_history=True)
        scope=self.begin(session)
        self.append(scope,0,16,expected=400)
        self.append(scope,1,expected=400)
        self.push(scope)
        draft=self.eventually(lambda:self.call("caption-read",scope).get("caption"))
        self.assertEqual(draft,{"stage":"partial","sequence":1,"text":"Tentative marker."})
        self.prefix_recognizer.assert_called_once()
        self.model.assert_not_called()
        # The browser sent only safe committed prefixes. Its ordinary VAD can
        # still trim uncommitted quiet frames down to the original eight-frame tail.
        local_pcm=FRAME*77+bytes(FRAME_BYTES*31)
        trimmed=local_pcm[:FRAME_BYTES*85]
        wrong=bytes([2])+trimmed[1:]
        self.call("utterance",{**scope,"pcm":base64.b64encode(wrong).decode()},expected=400)
        self.call("utterance",{**scope,"pcm":base64.b64encode(trimmed[:FRAME_BYTES*74]).decode()},expected=400)
        self.call("utterance",{"session":session,"pcm":base64.b64encode(trimmed).decode()},expected=400)
        admitted=self.call("utterance",{**scope,"pcm":base64.b64encode(trimmed).decode(),"review":False})
        self.call("caption-read",scope,expected=400)
        current=self.app.live.get(session)
        self.eventually(lambda:current.review_ready)
        self.call("confirm-review",{"session":session,"turn":admitted["turn"],"text":"Undelivered text."},expected=400)
        self.model.assert_not_called()
        checked=self.call("poll",{"session":session,"cursor":0})
        review=next(event for event in checked["events"] if event["type"]=="review")
        self.assertEqual(review["text"],"Fresh final marker.")
        self.recognizer.assert_called_once_with(trimmed,"/exact-fixture")
        self.model.assert_not_called()
        self.call("confirm-review",{"session":session,"turn":admitted["turn"],"text":"Owner-edited exact text."})
        self.eventually(lambda:self.model.call_count)
        payload=self.model.call_args.args[0]
        self.assertEqual(payload["messages"][-1]["content"],"Owner-edited exact text.")
        self.assertNotIn("Tentative marker.",str(payload))
        self.assertNotIn("Fresh final marker.",str(payload))
        self.call("close",{"session":session})
        self.call("caption-read",scope,expected=400)
        with self.studio.connect() as db:self.assertEqual(tuple(db.iterdump()),baseline)

    def test_slow_voice_recheck_does_not_block_hold_or_revive_capture(self):
        session=self.start(caption_preview=True,no_history=True)
        ready,release=Event(),Event()
        def slow_pin(_speaker):
            ready.set()
            release.wait(4)
            return None
        self.backend.preflight=slow_pin
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending=pool.submit(self.call,"caption-begin",{"session":session,"turn":0},expected=400)
            try:
                self.assertTrue(ready.wait(2))
                holding=pool.submit(self.call,"hold",{"session":session})
                self.assertEqual(holding.result(timeout=1),{"turn":1,"held":True})
            finally:
                release.set()
            self.assertIn("current listening voice turn",pending.result(timeout=2)["error"])
        self.prefix_recognizer.assert_not_called()
        self.model.assert_not_called()

    def test_prefix_cap_and_cancel_reopen_reject_old_capture_at_same_turn(self):
        session=self.start(caption_preview=True,no_history=True)
        old=self.begin(session)
        self.push(old,total=175)
        self.append(old,175,1,expected=400)
        self.call("caption-cancel",old)
        new=self.begin(session)
        self.assertNotEqual(new["capture"],old["capture"])
        self.call("caption-read",old,expected=400)
        self.append(old,0,1,expected=400)
        self.assertIsNone(self.call("caption-read",new)["caption"])
        self.model.assert_not_called()

    def test_uncooperative_cancellation_uses_shared_ordinary_asr_slot(self):
        entered,release,final_entered=Event(),Event(),Event()
        stops=[]
        self.addCleanup(release.set)
        def late(_pcm,_path,stop):
            stops.append(stop)
            entered.set()
            release.wait(2)
            return "Stale marker must never appear."
        self.prefix_recognizer.side_effect=late
        self.recognizer.side_effect=lambda *_:(final_entered.set() or "Ordinary fresh final.")
        session=self.start(caption_preview=True,no_history=True)
        scope=self.begin(session)
        self.push(scope)
        self.assertTrue(entered.wait(2))
        other=self.start()
        turn=self.call("utterance",{"session":other,"pcm":base64.b64encode(FRAME*20).decode(),"review":True})["turn"]
        ordinary=self.app.live.get(other)
        self.eventually(lambda:ordinary.active and ordinary.events and ordinary.events[-1].kind=="transcribing")
        self.call("hold",{"session":session})
        self.assertTrue(stops[0].is_set())
        self.call("caption-read",scope,expected=400)
        self.assertFalse(final_entered.is_set(),"the old ASR worker holds the shared slot until it actually returns")
        release.set()
        self.assertTrue(final_entered.wait(2))
        self.eventually(lambda:ordinary.review_ready)
        output=self.call("poll",{"session":other,"cursor":0})
        self.assertEqual(next(e for e in output["events"] if e["type"]=="review")["turn"],turn)
        self.assertNotIn("Stale marker",str(output))
        self.model.assert_not_called()
        state=self.call("resume",{"session":session})
        new=self.begin(session,state["turn"])
        self.assertNotEqual(new["capture"],scope["capture"])
        self.call("caption-append",{**scope,"turn":state["turn"],"offset":0,"pcm":base64.b64encode(FRAME).decode()},expected=400)
        self.call("caption-cancel",new)
        self.call("caption-read",new,expected=400)
        self.call("transcript-mode",{"session":session})
        self.call("caption-begin",{"session":session,"turn":state["turn"]+1},expected=400)


if __name__=="__main__":
    unittest.main()

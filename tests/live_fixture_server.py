"""Deterministic local backends for browser microphone and playback acceptance."""
import os
import sys
import tempfile
import time
from http.server import ThreadingHTTPServer
from cast_desk.server import App, Handler
from cast_desk.studio import Studio, synth, canonical_wav, audio_info, RATE
from cast_desk.shelf import Shelf
from test_voice_shelf import DexFixture

class LiveFixture:
    enabled=True
    def preflight(self,speaker):return
    def hear(self,pcm,stop):return "This synthetic microphone passage reached the transport."
    def generate(self,messages,stop):
        if os.environ.get("DEX_SPEECH_REVIEW_TEST"):
            assert messages[-1]["content"]=="Corrected test phrase."
        yield "The chamber is listening. "
        time.sleep(.6)
        yield "Your recording was not saved."
    def say(self,speaker,text,stop):
        raw=synth(speaker,text)
        if os.environ.get("DEX_LONG_REPLY"):
            n,pcm=audio_info(raw)
            return canonical_wav(pcm+b"\0"*(2*(8*RATE-n)))
        return raw

with tempfile.TemporaryDirectory() as home:
    studio=Studio(home,test_voices=True)
    studio.shelf=Shelf(studio,31337,request=DexFixture())
    if os.environ.get("DEX_PRONUNCIATION_FIXTURE"):
        studio.shelf.bind("codec","ready-voice","a"*16,True)
    if os.environ.get("DEX_RESTART_FIXTURE"):
        first=studio.import_take("2","Completed fixture take.",synth("codec","Completed fixture take."))
        studio.start("2","Interrupted synthetic take.","fixture-interrupted",first)
        with studio.connect() as c:
            c.execute("UPDATE job SET status='running' WHERE id='fixture-interrupted'")
    with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        server.app=App(studio)
        server.app.live.backend=LiveFixture()
        server.serve_forever()

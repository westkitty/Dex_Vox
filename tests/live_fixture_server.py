"""Deterministic local backends for browser microphone and playback acceptance."""
import os
import sys
import tempfile
import time
from http.server import ThreadingHTTPServer
from cast_desk.server import App, Handler
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.studio import Studio, synth, canonical_wav, audio_info, RATE, CAST
from cast_desk.shelf import Shelf
from test_voice_shelf import DexFixture

class LiveFixture:
    enabled=True
    def preflight(self,speaker):return
    def hear(self,pcm,stop):return "This synthetic microphone passage reached the transport."
    def generate(self,messages,stop):
        if messages[-1]["content"] == "Verify the fixture reply style.":
            stem = " This is a text chat. Reply directly and concisely."
            guidance = {
                "standard": "",
                "brief": " Response style: answer in one or two short, direct points. Do not steer into a new topic or ask a routine follow-up.",
                "deliberate": " Response style: use measured, well-separated thoughts and natural punctuation. Answer first; ask at most one useful follow-up when it helps.",
            }
            for speaker in ("dexgpt", "codec", "mabel"):
                for policy, suffix in guidance.items():
                    if messages[0]["content"] == CAST[speaker]["persona"] + stem + suffix:
                        yield f"Fixture reply style verified: {speaker} / {policy}."
                        return
            raise AssertionError("Unexpected fixture reply-style prompt.")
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
    if os.environ.get("DEX_VOICE_INTEGRITY_FIXTURE"):
        studio.shelf.bind("codec","ready-voice","a"*16,True)
    if os.environ.get("DEX_RESTART_FIXTURE"):
        first=studio.import_take("2","Completed fixture take.",synth("codec","Completed fixture take."))
        studio.start("2","Interrupted synthetic take.","fixture-interrupted",first)
        with studio.connect() as c:
            c.execute("UPDATE job SET status='running' WHERE id='fixture-interrupted'")
    with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        server.app=App(studio)
        server.app.live.backend=LiveFixture()
        if os.environ.get("DEX_ASR_VOCAB_FIXTURE"):
            server.app.profiles.update_settings("dexgpt",{
                "pronunciation":[{"text":"Cwm Idwal","spoken":"Koom Id-wal"}]
            })

            def recognize_hinted(_pcm, model, words):
                assert model=="/fixture" and words==("Cwm Idwal",)
                return "Cwm Idwal."

            ports=LiveEnginePorts(lambda *_: "Come Idle.",
                                  lambda *_: iter(("A synthetic reply.",)),
                                  lambda speaker,text,*_: synth(speaker,text),
                                  recognize_hinted=recognize_hinted)
            host=LiveBackend(studio,"vocabulary-fixture","/fixture",engines=ports)
            host.ollama=lambda path,*_: {"models":[{"name":"vocabulary-fixture:latest","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]}
            server.app.live.backend=host
        server.serve_forever()

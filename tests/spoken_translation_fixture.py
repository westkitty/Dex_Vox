"""Real localhost browser/API broker with a fake recognizer/model and audited Shelf fixture."""
import json
import sys
from http.server import ThreadingHTTPServer
from tempfile import TemporaryDirectory

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio
from test_spoken_translation import SpeechFixture
from test_voice_shelf import DexFixture


def forbid(*args):
    raise AssertionError("No production recognizer, stand-in or private service may run.")


def draft(payload, stop):
    instruction=payload["messages"][0]["content"]
    assert json.loads(payload["messages"][1]["content"]).get("source_text")
    phrase="Español provisional." if "English to Spanish" in instruction else "English draft."
    yield json.dumps({"translation":phrase},ensure_ascii=False)


if __name__=="__main__":
    with TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as broker:
        studio=Studio(root,renderer=forbid)
        studio.shelf=Shelf(studio,31337,request=DexFixture())
        studio.shelf.bind("codec","ready-voice","a"*16,True)
        app=broker.app=App(studio,model="fixture",whisper="/existing-test-model")
        try:
            app.spoken_translation.recognizer=SpeechFixture()
            backend=app.live.backend
            backend.engines=LiveEnginePorts(forbid,draft,backend.engines.render_exact)
            backend.ollama=lambda path,*_: {"models":[{"name":"fixture:latest","digest":"d"*64}]} if path=="/api/tags" else {"capabilities":["completion"]}
            broker.serve_forever()
        finally:
            app.close()

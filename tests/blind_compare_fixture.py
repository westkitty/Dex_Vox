"""Silent, isolated HTTP fixture for the real comparison route."""

import sys
import time
from tempfile import TemporaryDirectory
from http.server import ThreadingHTTPServer

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio

def refuse_audio(*_):
    raise AssertionError("The comparison fixture must not capture or synthesize audio.")

def respond(payload, stop):
    assert payload["model"]=="fixture:latest"
    assert len(payload["messages"])==2, "Only this speaker's prompt and this explicit cue."
    time.sleep(.3)
    if not stop.is_set():
        assert payload["messages"][1] == {"role":"user","content":"One cue only."}
        term = payload["messages"][0]["content"].split(".")[0].split()[-1]
        yield "Answer with " + term + "."

if __name__ == "__main__":
    with TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        studio=Studio(home)
        server.app=App(studio,model="fixture",whisper="/fixture")
        server.app.profiles.update_settings("codec",{"prompt":"Use crystal."})
        server.app.profiles.update_settings("mabel",{"prompt":"Use rain."})
        backend=LiveBackend(studio,"fixture","/fixture",engines=LiveEnginePorts(refuse_audio,respond,refuse_audio))
        backend.ollama=lambda path,*_: {"models":[{"name":"fixture:latest","digest":"1"*64}]} if path=="/api/tags" else {"capabilities":["completion"]}
        server.app.live.backend=backend
        try:
            server.serve_forever()
        finally:
            server.app.close()

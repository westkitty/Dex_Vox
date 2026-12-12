"""Silent, isolated HTTP fixture for the real Director and Live Talk routes."""

import sys
import time
from tempfile import TemporaryDirectory
from http.server import ThreadingHTTPServer

from fixture_model_broker import single_model_broker
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio

def refuse_audio(*_):
    raise AssertionError("The Director fixture must not capture or synthesize audio.")

def respond(payload, stop):
    assert payload["model"]=="fixture:latest"
    assert len(payload["messages"])==2, "Only this speaker's prompt and this explicit cue."
    time.sleep(.3)
    if not stop.is_set():
        yield "Local fixture reply."

if __name__ == "__main__":
    with TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        studio=Studio(home)
        server.app=App(studio,model="fixture",whisper="/fixture")
        backend=LiveBackend(studio,"fixture","/fixture",engines=LiveEnginePorts(refuse_audio,respond,refuse_audio))
        backend.ollama = single_model_broker("fixture:latest", "1" * 64)
        server.app.live.backend=backend
        try:
            server.serve_forever()
        finally:
            server.app.close()

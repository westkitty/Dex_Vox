"""Loopback fixture for the real draft translation UI and digest-pinned route."""
from http.server import ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
import sys

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio


def refuse_audio(*_):
    raise AssertionError("Translation fixture must not open a microphone or voice.")


def respond(payload, stop):
    assert payload["model"] == "fixture:latest"
    assert payload["format"]["required"] == ["translation"]
    assert len(payload["messages"]) == 2
    system, user = payload["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    text = json.loads(user["content"])["source_text"]
    answers = {"The letter is ready.": "La carta está lista.", "La carta está lista.": "The letter is ready."}
    if not stop.is_set():
        yield json.dumps({"translation": answers[text]}, ensure_ascii=False)


if __name__ == "__main__":
    with TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as server:
        studio = Studio(home)
        server.app = App(studio, model="fixture")
        backend = LiveBackend(studio, "fixture", None, engines=LiveEnginePorts(refuse_audio, respond, refuse_audio))
        backend.ollama = lambda path, *_: ({"models": [{"name": "fixture:latest", "digest": "1"*64}]}
                                           if path == "/api/tags" else {"capabilities": ["completion"]})
        server.app.live.backend = backend
        try:
            server.serve_forever()
        finally:
            server.app.close()

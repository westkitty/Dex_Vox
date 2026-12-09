"""Synthetic HTTP fixture with installed chat/embedding tags and no audio path."""

import sys
from http.server import ThreadingHTTPServer
from tempfile import TemporaryDirectory

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio


def no_audio(*args):
    raise AssertionError("Text mode must not open the microphone or synthesize speech.")


def stream(payload, _stop):
    yield f"Actual fixture reply budget: {payload['options']['num_predict']} tokens."


class FixtureBackend(LiveBackend):
    def ollama(self, path, data=None, timeout=4):
        if path == "/api/tags":
            return {"models": [{"name": "test:latest","digest":"1"*64}, {"name": "embed:latest","digest":"2"*64},
                               {"name":"alias:latest","digest":"3"*64,"remote_model":"fixture-cloud-only"},
                               {"name":"unknown:cloud","digest":"4"*64},
                               {"name":"missing-digest:latest"}, {"name":"second:latest","digest":"5"*64}]}
        if path == "/api/show":
            assert data["model"] in {"test:latest","embed:latest","second:latest"}
            return {"capabilities": ["embedding" if data["model"] == "embed:latest" else "completion"]}
        if path == "/api/generate":
            assert data["model"] in {"test:latest","second:latest"}
            return {}
        if path == "/api/ps":
            return {"models": [{"name": "test:latest"}, {"name":"second:latest"}]}
        raise AssertionError(f"Unexpected fixture model operation: {path}")


if __name__ == "__main__":
    with TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as server:
        studio = Studio(home)
        server.app = App(studio, model="test", whisper="/fixture")
        server.app.live.backend = FixtureBackend(
            studio, "test", "/fixture", engines=LiveEnginePorts(no_audio, stream, no_audio)
        )
        try:
            server.serve_forever()
        finally:
            server.app.close()

"""Exact App, ASR and Shelf protocol journey with disposable synthetic engines."""
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio
from test_spoken_roundtable import FixtureTransport


def forbid(*_):
    raise AssertionError("Fixture must never call another model or a substitute voice.")


def hear(pcm, _):
    assert 8000 <= len(pcm) <= 256000 and len(pcm) % 2 == 0
    assert any(pcm), "Synthetic input should carry a nonzero signal."
    return "Unreviewed fixture words."


if __name__ == "__main__":
    with TemporaryDirectory() as root, ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as host:
        studio = Studio(root, renderer=forbid)
        transport = FixtureTransport()
        studio.shelf = Shelf(studio, 21345, request=transport)
        for speaker in ("codec", "projector"):
            fixture = "fixture-" + speaker
            studio.shelf.bind(speaker, fixture, transport.profiles[fixture]["fingerprint"], True)
        recognizer = Path(root) / "fixture-asr"
        recognizer.mkdir()
        app = host.app = App(studio, model="fixture", whisper=recognizer)
        app.live.backend.engines = LiveEnginePorts(hear, forbid, forbid)
        app.live.backend.ollama = lambda path, *_: (
            {"models": [{"name": "fixture:latest", "digest": "a" * 64}]}
            if path == "/api/tags" else {"capabilities": ["completion"]}
        )
        try:
            host.serve_forever()
        finally:
            app.close()

"""Browser-only local fixture; no physical microphone, MLX weights or external calls."""
import json
from http.server import ThreadingHTTPServer
from math import pi, sin
from pathlib import Path
import signal
import struct
import tempfile
import wave

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav


DRAFT = "Tentative fixture only."
LATER_DRAFT = "New tentative fixture after more audio."
FINAL = "Fresh final fixture."
EDITED = "Only the owner-edited fixture reaches inference."
REPLY = "The owner-approved edit reached the fixture."


def make_audio(path, *, tone_seconds=3):
    rate = 48_000
    with wave.open(str(path), "wb") as target:
        target.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        target.writeframes(bytes(2 * 16_800))
        # More than the first 75 capture frames, with time to see a partial.
        target.writeframes(b"".join(struct.pack("<h", round(9000*sin(2*pi*147*i/rate)))
                                    for i in range(tone_seconds * rate)))
        target.writeframes(bytes(2 * 6 * rate))


def chat(payload, _stop):
    if payload["messages"][-1]["content"] == EDITED:
        yield REPLY
    else:
        yield "Fixture received text without the exact approved edit."


def run():
    approved = canonical_wav(b"\x10\x00" * 12_000)
    fallback = canonical_wav(b"\x20\x00" * 6_000)

    def render(_speaker, text, *_args):
        return approved if text == REPLY else fallback

    def shutdown(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    with tempfile.TemporaryDirectory(prefix="dex-caption-browser-") as root:
        wav = Path(root, "synthetic.wav")
        make_audio(wav, tone_seconds=4)
        studio = Studio(Path(root, "studio"), test_voices=True, renderer=render)
        app = App(studio, model="fixture", whisper="/synthetic-fixture")
        ports = LiveEnginePorts(lambda *_: FINAL, chat, render)
        backend = LiveBackend(studio, "fixture", "/synthetic-fixture", engines=ports,
                              prefix_recognizer=lambda pcm,*_: DRAFT if len(pcm)<125*640 else LATER_DRAFT)
        backend.ollama = lambda path, *_args, **_kwargs: (
            {"models": [{"name": "fixture:latest", "digest": "d" * 64}]} if path == "/api/tags"
            else {"capabilities": ["completion"]}
        )
        app.live.backend = backend
        try:
            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                server.app = app
                print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}/", "wav": str(wav)}), flush=True)
                server.serve_forever()
        finally:
            app.close()


if __name__ == "__main__":
    run()

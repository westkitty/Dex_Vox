"""Owner-invoked loopback browser timing lab. Never an application provider."""
import argparse
from hashlib import sha256
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import signal
import sys
import tempfile
import wave

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio
from live_caption_fixture import make_audio
from scripts.mlx_hardware_acceptance import _absolute, _check, _identity, _scan
from scripts.native_resident_prefix_lab import NativeResidentLab
from scripts.resident_prefix_bench import ResidentPrefixBench, ResidentError


ROUTE_HEADER = "X-Dex-Caption-Timing-Lab"


class LabBackend(LiveBackend):
    """Use exactly one warmed local worker; final ASR gets its own complete input."""

    def __init__(self, studio, worker, stats):
        def no_reply(*_):
            raise AssertionError("Browser timing must stop before approving or rendering a reply.")

        self.lab_worker, self.stats = worker, stats
        super().__init__(studio, "timing-fixture", "/fixture-only",
                         engines=LiveEnginePorts(no_reply, no_reply, no_reply),
                         prefix_recognizer=self.preview)
        self.ollama = lambda path, *_args, **_kwargs: (
            {"models": [{"name": "timing-fixture:latest", "digest": "d"*64}]}
            if path == "/api/tags" else {"capabilities": ["completion"]}
        )

    def preview(self, pcm, _path, stop):
        result = self.lab_worker.preview(pcm, stop)
        if result is None:
            return ""
        self.stats["prefix"].append({"ms": result.decode_roundtrip_ms, "input_ms": len(pcm)//32})
        return result.text

    def hear(self, pcm, stop, *, spelling=()):
        with self.asr_lock:
            if stop.is_set():
                return ""
            if spelling:
                raise ResidentError("Spelling hints are not part of this lab.")
            result = self.lab_worker.final(pcm, stop)
            if result is None:
                return ""
            self.stats["final"].append({"ms": result.decode_roundtrip_ms, "input_ms": len(pcm)//32})
            return result.text


class LabHandler(Handler):
    def allowed(self, mcp=False):
        # Chromium's worklet script loader does not attach the page's custom
        # header. Release exactly the inert source file to the host check;
        # every asset that can initiate a request and every API stays gated.
        if not mcp and self.command == "GET" and self.path == "/capture.js":
            return super().allowed()
        if mcp or not secrets.compare_digest(self.headers.get(ROUTE_HEADER, ""), self.server.lab_nonce):
            return False
        return super().allowed(mcp)

    def do_GET(self):
        if self.path == "/fixture-metrics":
            if not self.allowed():
                return self.json(403, {"error":"Loopback timing fixture required."})
            return self.json(200, self.server.lab_stats)
        return super().do_GET()


def copy_native_fixture(args, destination):
    source = _absolute(args.fixture_wav)
    limit = 5 * 32_000 + 8192
    pin = _scan(source, args.fixture_sha256, limit)
    try:
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as fixture:
            if _identity(os.fstat(fixture.fileno())) != pin:
                raise ResidentError("The pinned fixture changed before reading.")
            wav_bytes = fixture.read(limit + 1)
            if (_identity(os.fstat(fixture.fileno())) != pin or len(wav_bytes) > limit
                    or sha256(wav_bytes).hexdigest() != args.fixture_sha256):
                raise ResidentError("The exact synthetic fixture checksum did not match.")
        with wave.open(BytesIO(wav_bytes), "rb") as stream:
            shape = (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getcomptype())
            frames = stream.getnframes()
            if shape != (1, 2, 16_000, "NONE") or not 48_000 <= frames <= 80_000:
                raise ResidentError("Use a pinned 3–5 second, mono 16 kHz PCM16 synthetic speech WAV.")
            raw = stream.readframes(frames)
        if len(raw) != 2*frames or not any(raw):
            raise ResidentError("The pinned synthetic speech WAV is truncated or silent.")
        _check(source, pin)
    except (OSError, wave.Error, EOFError):
        raise ResidentError("Cannot read the pinned synthetic fixture.") from None
    # Duplicate 16 kHz samples to 48 kHz, matching the microphone fixture's
    # capture format. Input and padding transfer from temp-only WAV, not a device.
    rendered = bytearray(6*frames)
    for i in range(frames):
        rendered[6*i:6*i+6] = raw[2*i:2*i+2] * 3
    with wave.open(str(destination), "wb") as out:
        out.setparams((1, 2, 48_000, 0, "NONE", "not compressed"))
        out.writeframes(bytes(2 * 16_800))
        out.writeframes(rendered)
        out.writeframes(bytes(2 * 6 * 48_000))


def run(args):
    def shutdown(_signal, _frame):
        raise SystemExit(0)

    def no_reply(*_):
        raise AssertionError("The timing lab must never synthesize a reply.")

    signal.signal(signal.SIGTERM, shutdown)
    worker = None
    app = None
    with tempfile.TemporaryDirectory(prefix="vox-resident-browser-") as root:
        try:
            wav = Path(root, "synthetic-input.wav")
            if args.native:
                copy_native_fixture(args, wav)
                worker = NativeResidentLab(args.model_dir, config_sha256=args.config_sha256,
                                           weights_sha256=args.weights_sha256)
            else:
                make_audio(wav)
                worker = ResidentPrefixBench()
            stats = {"prepare_ms":worker.prepare(), "prefix":[], "final":[]}
            studio = Studio(Path(root, "fixture-store"), test_voices=True, renderer=no_reply)
            app = App(studio, model="timing-fixture", whisper="/fixture-only")
            app.live.backend = LabBackend(studio, worker, stats)
            with ThreadingHTTPServer(("127.0.0.1", 0), LabHandler) as server:
                server.app, server.lab_stats = app, stats
                server.lab_nonce = secrets.token_hex(24)
                print(json.dumps({"url":f"http://127.0.0.1:{server.server_port}/", "wav":str(wav),
                                  "nonce":server.lab_nonce, "native":args.native}), flush=True)
                server.serve_forever()
        finally:
            try:
                if app is not None:
                    app.close()
            finally:
                if worker is not None:
                    worker.close()  # An unverified reap fails the entire lab.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--authorized-synthetic-fixture", action="store_true")
    for name in ("model-dir", "fixture-wav"):
        parser.add_argument("--"+name,type=Path)
    for name in ("config-sha256", "weights-sha256", "fixture-sha256"):
        parser.add_argument("--"+name)
    args = parser.parse_args()
    native_fields = (args.model_dir,args.fixture_wav,args.config_sha256,args.weights_sha256,args.fixture_sha256)
    if args.native and (not args.authorized_synthetic_fixture or not all(native_fields)):
        parser.error("Native proof requires explicit synthetic-fixture approval and all pinned paths and checksums.")
    if not args.native and (args.authorized_synthetic_fixture or any(native_fields)):
        parser.error("Pinned input options are only allowed for the explicit native lab.")
    try:
        run(args)
    except (Exception, KeyboardInterrupt):
        print("Browser timing fixture did not complete its bounded local proof.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

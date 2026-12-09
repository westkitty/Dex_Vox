"""Isolated wording fixture: exact synthetic tone, known ASR metadata, no audio writes."""
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import signal
import struct
from tempfile import TemporaryDirectory

from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav


def main():
    def stop(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM,stop)
    with TemporaryDirectory(prefix="vox-wording-followthrough-") as root:
        studio=Studio(root)
        scene=studio.add_scene("Discrepancy follow-through fixture")["id"]
        line=studio.add_line(scene,"dexgpt","Keep the light on.",0)["lines"][0]["id"]
        block=struct.pack("<h",3500)*40+struct.pack("<h",-3500)*40
        wave=canonical_wav(block*1800)
        studio.import_take(line,"Keep the light on.",wave)
        take=studio.scene(scene)["lines"][0]["active"]
        app=App(studio,whisper="synthetic-wording-only")
        digest=sha256(wave).hexdigest()

        def recognize(raw):
            assert sha256(raw).hexdigest()==digest,"The selected recording's exact WAV must be used."
            return "Keep the lights off."

        app._transcribe=recognize
        with studio.connect() as db:
            before=tuple(db.iterdump())
        try:
            with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
                server.app=app
                print(json.dumps({"url":f"http://127.0.0.1:{server.server_port}","scene":scene,
                                  "take":take,"sha256":digest}),flush=True)
                server.serve_forever()
        finally:
            app.close()
            assert sha256(studio.wav(take)).hexdigest()==digest
            with studio.connect() as db:
                assert tuple(db.iterdump())==before,"Discrepancy follow-through mutated the fixture."


if __name__=="__main__":
    main()

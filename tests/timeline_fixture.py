"""Local isolated production fixture with exact, synthetic sample counts."""
import os
import sys
import tempfile
from http.server import ThreadingHTTPServer
from cast_desk import server as app_server
from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav

with tempfile.TemporaryDirectory() as home:
    studio=Studio(home)
    sid=studio.add_scene("Timeline fixture")["id"]
    first=studio.add_line(sid,"dexgpt","Test one.",125)["lines"][0]["id"]
    second=studio.add_line(sid,"codec","Test two.",0)["lines"][1]["id"]
    studio.import_take(first,"Original take.",canonical_wav(b"\x01\x01"*2401))
    studio.import_take(first,"Selected take.",canonical_wav(b"\x01\x01"*4801))
    studio.import_take(second,"Second take.",canonical_wav(b"\x02\x02"*4799))
    if os.environ.get("DEX_WORDING_TEST"):
        def recognize(raw, model):
            assert model == "fixture-only-msa"
            if raw == canonical_wav(b"\x01\x01"*2401):
                return "Original fixture wording."
            if raw == canonical_wav(b"\x01\x01"*4801):
                return "Selected selected."
            if raw == canonical_wav(b"\x02\x02"*4799):
                return "Second take."
            raise AssertionError("Wording check did not use an exact selected fixture WAV.")
        app_server.transcribe = recognize
    with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as s:
        s.app=App(studio,whisper="fixture-only-msa" if os.environ.get("DEX_WORDING_TEST") else None)
        s.serve_forever()

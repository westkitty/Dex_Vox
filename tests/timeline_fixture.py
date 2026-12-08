"""Local isolated production fixture with exact, synthetic sample counts."""
import sys
import tempfile
from http.server import ThreadingHTTPServer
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
    with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as s:
        s.app=App(studio)
        s.serve_forever()

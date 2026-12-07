"""Isolated fake DexDiffusion contract, for browser verification only."""
import sys
import tempfile
from http.server import ThreadingHTTPServer
from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio
from test_voice_shelf import DexFixture

with tempfile.TemporaryDirectory() as home:
    studio=Studio(home,test_voices=True)
    studio.shelf=Shelf(studio,31337,request=DexFixture())
    with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        server.app=App(studio)
        server.serve_forever()

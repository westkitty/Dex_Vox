"""One deterministic candidate; no real voice, profile mutations or external transport."""
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import signal
import struct
from tempfile import TemporaryDirectory

from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio, canonical_wav
from test_voice_shelf import DexFixture


class AuditionFixture(DexFixture):
    voice=canonical_wav((struct.pack("<h",12800)*40+struct.pack("<h",-12800)*40)*1560)
    digest=sha256(voice).hexdigest()

    def __init__(self):
        super().__init__()
        self.profiles["ab-draft"]=self.make("ab-draft","Exact test draft")
        self.initial={name:row["approval"]["state"] for name,row in self.profiles.items()}

    def __call__(self,path,body=None,binary=False):
        if body is not None and not path.endswith("/auditions"):
            raise AssertionError("The comparison browser must never assign, approve or synthesize a voice.")
        return super().__call__(path,body,binary)


def main():
    def shutdown(_signal,_frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM,shutdown)
    fixture=AuditionFixture()
    with TemporaryDirectory(prefix="vox-ab-fixture-") as folder:
        studio=Studio(Path(folder)/"isolated-studio",test_voices=True)
        studio.shelf=Shelf(studio,31337,request=fixture)
        app=App(studio)
        try:
            with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
                server.app=app
                print(json.dumps({"endpoint":f"http://127.0.0.1:{server.server_port}",
                                  "candidate_sha256":fixture.digest}),flush=True)
                server.serve_forever()
        finally:
            app.close()
            assert studio.shelf.bindings()=={}
            assert {name:row["approval"]["state"] for name,row in fixture.profiles.items()}==fixture.initial


if __name__=="__main__":
    main()

"""Private long tone for the exact approved pronunciation rehearsal contract."""
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import signal
import struct
from tempfile import TemporaryDirectory

from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio, canonical_wav
from test_voice_shelf import DexFixture


class SafeFixture(DexFixture):
    def __init__(self):
        super().__init__()
        period=struct.pack("<h",3400)*40+struct.pack("<h",-3400)*40
        self.voice=canonical_wav(period*1500)
        self.digest=sha256(self.voice).hexdigest()
        self.rendered=[]

    def __call__(self,path,body=None,binary=False):
        if body is not None:
            assert path=="/api/voice/render","No voice or approval mutation belongs in this fixture."
            assert body["profile_id"]=="ready-voice" and body["save_prompts"] is False
            assert set(body)=={"profile_id","engine","text","save_prompts"}
            self.rendered.append(body["text"])
        return super().__call__(path,body,binary)


def main():
    def shutdown(_signal,_frame):
        raise SystemExit(0)

    def fail_renderer(*_args,**_kwargs):
        raise AssertionError("Pronunciation rehearsal must not substitute an ordinary renderer.")

    signal.signal(signal.SIGTERM,shutdown)
    fixture=SafeFixture()
    with TemporaryDirectory(prefix="vox-pronunciation-rules-") as root:
        studio=Studio(root,renderer=fail_renderer,test_voices=False)
        studio.shelf=Shelf(studio,31337,request=fixture)
        studio.shelf.bind("codec","ready-voice","a"*16,reviewed=True)
        binding=studio.shelf.bindings()
        app=App(studio,model="rehearsal-fixture")
        # Possible service-readiness polling stays fixture-only.
        app.live.backend.ollama=lambda path,*_args,**_kwargs:(
            {"models":[{"name":"rehearsal-fixture:latest","digest":"a"*64}]}
            if path=="/api/tags" else {"capabilities":["completion"]}
        )
        with studio.connect() as db:
            original=tuple(db.iterdump())
        try:
            with ThreadingHTTPServer(("127.0.0.1",0),Handler) as http:
                http.app=app
                print(json.dumps({"url":f"http://127.0.0.1:{http.server_port}","sha256":fixture.digest}),flush=True)
                http.serve_forever()
        finally:
            app.close()
            assert studio.shelf.bindings()==binding
            assert studio.shelf.audio(fixture.digest) is None
            with studio.connect() as db:
                assert tuple(db.iterdump())==original


if __name__=="__main__":
    main()

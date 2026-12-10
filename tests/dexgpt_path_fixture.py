"""Production voice gate and text session, with a deterministic local model stand-in."""
import sys
import tempfile
import time
from http.server import ThreadingHTTPServer
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.shelf import Shelf
from cast_desk.studio import Studio, Problem
from test_voice_shelf import DexFixture

class TextFixture(LiveBackend):
    catalog = {name: str(i)*64 for i, name in
               enumerate(("test:latest", "second:latest", "third:latest"), 1)}
    resident = None

    def ollama(self,path,data=None,timeout=4):
        if path=="/api/tags":
            return {"models":[{"name":name,"digest":digest} for name,digest in self.catalog.items()]}
        if path=="/api/show":
            return {"capabilities":["completion"]}
        if path=="/api/ps":
            assert data is None
            return {"models":[self.resident] if self.resident else []}
        if path=="/api/generate":
            assert data["model"] in self.catalog and "prompt" not in data
            assert data["keep_alive"] == "90s" and data["stream"] is False
            selected = data["model"]
            time.sleep(.5)
            # Go through production warm/receipt validation, only fake the broker.
            self.resident = {"name": selected, "model": selected,
                             "digest": self.catalog[selected],
                             "context_length": data["options"]["num_ctx"]}
            return {"done": True}
        raise AssertionError("Unexpected fixture model operation.")
    def generate(self,messages,stop,**kwargs):
        assert "DexGPT" in messages[0]["content"] and "text chat" in messages[0]["content"]
        if messages[-1]["content"]=="Fail this fixture turn.":
            time.sleep(.8)
            raise Problem("Fixture model unavailable.")
        time.sleep(.4)
        if len(messages)>2:
            yield "The first receipt is still on the desk. The drawer is empty. The ledger is closed. The seal is intact. The copy is signed. The last page is here."
        else:
            yield "Receipt checked. The useful part is intact."
    def hear(self,*args):
        raise AssertionError("The text path must not transcribe audio.")
    def say(self,*args,**kwargs):
        raise AssertionError("The text path must not synthesize audio.")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as home:
        studio=Studio(home)
        studio.shelf=Shelf(studio,31337,request=DexFixture())
        with ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
            server.app=App(studio,model="test",whisper="/fixture")
            server.app.live.backend=TextFixture(studio,"test","/fixture")
            server.serve_forever()

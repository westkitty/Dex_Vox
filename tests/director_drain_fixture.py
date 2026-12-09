"""Actual local Director HTTP with one deliberately delayed private text worker."""
from http.server import ThreadingHTTPServer
import json
import signal
from tempfile import TemporaryDirectory
from threading import Event

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.server import App, Handler
from cast_desk.studio import Studio


def refuse_audio(*_args,**_kwargs):
    raise AssertionError("The roundtable fixture must never capture, load, or synthesize audio.")


def main():
    def shutdown(_signal,_frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM,shutdown)
    entered,release=Event(),Event()

    def reply(payload,stop):
        assert payload["model"]=="fixture:latest" and len(payload["messages"])==2
        cue=payload["messages"][-1]["content"]
        assert cue in {"Hold the obsolete cue.","Use only the new cue."}
        if cue=="Hold the obsolete cue.":
            entered.set()
            # Deliberately keep the fixture worker alive after cancellation
            # until the browser proves host and interface both see that drain.
            assert release.wait(12),"Browser did not release the scoped fixture in time."
            if not stop.is_set():
                yield "An obsolete reply, never for the open round."
        else:
            yield "The new round’s explicit fixture reply."

    class FixtureHandler(Handler):
        def do_GET(self):
            if self.path in ("/fixture/text-worker","/fixture/release-text-worker"):
                if not self.allowed():
                    return self.json(403,{"error":"Loopback fixture only."})
                if self.path.endswith("release-text-worker"):
                    release.set()
                return self.json(200,{"text_worker_entered":entered.is_set()})
            return super().do_GET()

    with TemporaryDirectory(prefix="vox-director-drain-") as directory:
        studio=Studio(directory,renderer=refuse_audio)
        app=App(studio,model="fixture",whisper="/fixture-only")
        backend=LiveBackend(studio,"fixture","/fixture-only",engines=LiveEnginePorts(refuse_audio,reply,refuse_audio))
        backend.ollama=lambda path,*_args,**_kwargs: (
            {"models":[{"name":"fixture:latest","digest":"1"*64}]}
            if path=="/api/tags" else {"capabilities":["completion"]}
        )
        app.live.backend=backend
        with studio.connect() as db:
            baseline=tuple(db.iterdump())
        try:
            with ThreadingHTTPServer(("127.0.0.1",0),FixtureHandler) as http:
                http.app=app
                print(json.dumps({"url":f"http://127.0.0.1:{http.server_port}"}),flush=True)
                http.serve_forever()
        finally:
            release.set()
            app.close()
            with studio.connect() as db:
                assert tuple(db.iterdump())==baseline,"Private roundtable must not persist text or voice changes."


if __name__=="__main__":
    main()

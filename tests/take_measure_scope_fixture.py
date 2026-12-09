"""Private Recording Desk fixture with an exact clipped take and a quieter retake."""
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import signal
import struct
from tempfile import TemporaryDirectory

from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav
from cast_desk.take_metrics import WINDOW


def immutable_line_fields(db):
    return [tuple(row) for row in db.execute("SELECT id, scene, ord, speaker, text, gap FROM line ORDER BY id")]


def main():
    def shutdown(_signal,_frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM,shutdown)
    with TemporaryDirectory(prefix="vox-take-measure-") as folder:
        studio=Studio(folder)
        sid=studio.add_scene("Exact measurement fixture")["id"]
        lid=studio.add_line(sid,"dexgpt","Synthetic take metrics.",0)["lines"][0]["id"]
        quiet=b"\0\0"*WINDOW
        moderate=(struct.pack("<hh",8192,-8192))*(WINDOW//2)
        clipping=(struct.pack("<hh",32767,-32768))*(WINDOW//2)
        ids={}
        for name,pcm in (("moderate",quiet+moderate*2+quiet*2),("clipped",quiet+clipping+quiet*2)):
            wav=canonical_wav(pcm)
            studio.import_take(lid,"Synthetic take metrics.",wav)
            ids[name]={"id":studio.scene(sid)["lines"][0]["active"],"sha256":sha256(wav).hexdigest()}
        app=App(studio)
        with studio.connect() as db:
            store_before=tuple(db.iterdump())
            lines_before=immutable_line_fields(db)
        try:
            with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
                server.app=app
                print(json.dumps({"url":f"http://127.0.0.1:{server.server_port}","scene":sid,"takes":ids}),flush=True)
                server.serve_forever()
        finally:
            app.close()
            for take in ids.values():
                assert sha256(studio.wav(take["id"])).hexdigest()==take["sha256"]
            # The selected take may change through the explicit user route,
            # but bounded read-only analysis must not change any other table.
            with studio.connect() as db:
                store_after=tuple(db.iterdump())
                assert immutable_line_fields(db)==lines_before
            filter_selection=lambda rows:[row for row in rows if not row.startswith('INSERT INTO "line"')]
            assert filter_selection(store_before)==filter_selection(store_after)


if __name__=="__main__":
    main()

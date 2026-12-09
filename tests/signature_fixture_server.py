"""Isolated browser fixture for manually reviewed signature references."""
from array import array
from http.server import ThreadingHTTPServer
from math import sin
import tempfile

from cast_desk.server import App, Handler
from cast_desk.studio import RATE, Studio, canonical_wav

with tempfile.TemporaryDirectory(prefix="vox-signature-fixture-") as folder:
    studio = Studio(folder)
    scene = studio.add_scene("Reference fixture")["id"]
    for n, speaker in enumerate(("codec", "mabel")):
        line = studio.add_line(scene, speaker, "Synthetic fixture audio.", 0)["lines"][-1]["id"]
        pcm = array("h", (int(1200 * sin(i * (0.06 + 0.02 * n))) for i in range(RATE * 2)))
        studio.import_take(line, "Synthetic fixture audio.", canonical_wav(pcm.tobytes()))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.app = App(studio)
        try:
            print(server.server_port, flush=True)
            server.serve_forever()
        finally:
            server.app.close()

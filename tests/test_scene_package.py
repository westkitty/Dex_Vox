import io
import tempfile
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from types import SimpleNamespace
from cast_desk.server import Handler
from cast_desk.studio import Studio, Problem, audio_info, canonical_wav
from cast_desk.scene_package import export_package, read_package, import_package


class PackageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.studio = Studio(self.root + "/original")
        self.sid = self.studio.add_scene("Private scene")["id"]
        self.first = self.studio.add_line(self.sid, "dexgpt", "One.", 125)["lines"][0]["id"]
        second = self.studio.add_line(self.sid, "codec", "Two.", 0)["lines"][1]["id"]
        self.take = self.studio.import_take(self.first, "One.", canonical_wav(b"\1\1" * 2401))
        self.studio.import_take(second, "Two.", canonical_wav(b"\2\2" * 4799))

    def package(self, revision=None):
        file = io.BytesIO()
        export_package(self.studio, self.sid, revision or self.studio.scene(self.sid)["timing"]["revision"], file)
        return file.getvalue()

    def test_deterministic_selected_audio_and_roundtrip(self):
        before = self.studio.export(self.sid)
        raw = self.package()
        self.assertEqual(raw, self.package())
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read("mix.wav"), before)
            sizes = [audio_info(z.read("stems/" + s + ".wav")) for s in ("dexgpt", "codec")]
            self.assertEqual([s[0] for s in sizes], [10200, 10200])
            self.assertEqual(sizes[1][1][:10802], bytes(10802))
            self.assertEqual(sizes[0][1][10802:], bytes(4799 * 2))
            self.assertEqual(z.read("takes/01.wav"), self.studio.wav(self.take))
        p = read_package(io.BytesIO(raw))
        self.assertEqual(p["timing"]["title"], "Private scene")
        target = Studio(self.root + "/isolated")
        imported = import_package(target, io.BytesIO(raw))
        self.assertNotEqual(imported["id"], self.sid)
        self.assertEqual(target.export(imported["id"]), before)
        self.assertEqual([x["active"] == self.take for x in imported["lines"]], [False, False])

    def test_stale_and_unfinished_scene_rejected(self):
        rev = self.studio.scene(self.sid)["timing"]["revision"]
        self.studio.add_line(self.sid, "dexgpt", "Missing.", 0)
        with self.assertRaisesRegex(Problem, "Refresh"):
            self.package(rev)
        with self.assertRaisesRegex(Problem, "take"):
            self.package()

    def test_zip_traversal_and_tampered_mix_rejected_before_import(self):
        raw = self.package()
        for replacement, extra in [(b"bad", None), (None, "../unexpected")]:
            with self.subTest(extra=extra):
                candidate = io.BytesIO()
                with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(candidate, "w") as dst:
                    for n in src.namelist():
                        dst.writestr(n, replacement if replacement and n == "mix.wav" else src.read(n))
                    if extra:
                        dst.writestr(extra, b"bad")
                target = Studio(self.root + "/isolated")
                before = target.scenes()
                with self.assertRaises(Problem):
                    import_package(target, candidate)
                self.assertEqual(target.scenes(), before)

    def test_http_streams_local_only_zip_and_requires_current_revision(self):
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            server.app = SimpleNamespace(studio=self.studio)
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                revision = self.studio.scene(self.sid)["timing"]["revision"]
                path = f"http://127.0.0.1:{server.server_port}/production/{self.sid}"
                with urlopen(path + "?rev=" + revision, timeout=3) as reply:
                    raw = reply.read()
                    self.assertEqual(reply.headers.get_content_type(),"application/zip")
                    self.assertEqual(int(reply.headers["Content-Length"]),len(raw))
                    self.assertEqual(reply.headers["Cache-Control"],"no-store")
                self.assertEqual(raw,self.package(revision))
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(path+"?rev="+revision,headers={"Sec-Fetch-Site":"cross-site"}),timeout=3)
                error.exception.close()
                self.assertEqual(error.exception.code,403)
                with self.assertRaises(HTTPError) as error:
                    urlopen(path,timeout=3)
                error.exception.close()
                self.assertEqual(error.exception.code,400)
            finally:
                server.shutdown()
                worker.join(timeout=3)

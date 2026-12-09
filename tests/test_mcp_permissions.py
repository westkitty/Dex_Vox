"""Real loopback HTTP proofs with synthetic local data and fixture credentials."""
from base64 import b64decode
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import Mock, patch

from cast_desk.server import App, Handler, MCP_AUDITION_SECONDS, WIDGET
from cast_desk.studio import Studio, canonical_wav


FIXTURE_KEY = "loopback-only-test-key-not-a-credential"
AUDIO = canonical_wav(b"\x01\x02" * 4000)


@contextmanager
def broker(app):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.app = app
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(2)


class McpPermissionFixture(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.studio = Studio(root.name, renderer=Mock(return_value=AUDIO))
        self.app = App(self.studio, key=FIXTURE_KEY)
        self.addCleanup(self.app.close)
        self.port = self.enterContext(broker(self.app))

    def post(self, body, *, key=FIXTURE_KEY, origin=None, path="/mcp"):
        headers = {"content-type": "application/json"}
        if key is not None:
            headers["authorization"] = "Bearer " + key
        if origin is not None:
            headers["origin"] = origin
        conn = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request("POST", path, body=json.dumps(body), headers=headers)
            response = conn.getresponse()
            raw = response.read()
            return response.status, dict(response.getheaders()), json.loads(raw) if raw else None
        finally:
            conn.close()

    @staticmethod
    def message(method, params=None, rid=1):
        return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}

    def rpc(self, method, params=None):
        status, headers, result = self.post(self.message(method, params))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(status, 200)
        return result

    def call(self, name, **arguments):
        return self.rpc("tools/call", {"name": name, "arguments": arguments})

    def test_loopback_mcp_requires_exact_bearer_before_any_processing(self):
        hello = self.message("initialize", {"protocolVersion": "2025-11-25"})
        for key in (None, "wrong-fixture-key", ""):
            status, headers, result = self.post(hello, key=key)
            self.assertEqual((status, result), (401, None))
            self.assertEqual(headers["WWW-Authenticate"], "Bearer")
            self.assertNotIn(FIXTURE_KEY, str(headers))
        self.assertEqual(self.post(hello, origin="https://example.invalid")[0], 403)
        self.assertEqual(self.post(hello, origin=f"http://127.0.0.1:{self.port}")[0], 403)
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "2025-11-25"})["result"]["protocolVersion"],
                         "2025-11-25")
        self.app.key = ""
        self.assertEqual(self.post(hello)[0], 401)

    def test_private_history_imports_and_voice_authority_not_exposed(self):
        scene = self.studio.add_scene("Fixture title not serialized")["id"]
        line = self.studio.add_line(scene, "codec", "Fixture protected script.", 0)["lines"][0]["id"]
        imported = self.studio.import_take(line, "Fixture protected script.", AUDIO)
        with self.studio.connect() as con:
            con.execute("INSERT INTO talk(session,speaker,user,reply) VALUES(?,?,?,?)",
                        ("private-fixture-talk", "codec", "Private fixture input.", "Private fixture reply."))
        shelf = Mock()
        shelf.library.return_value = [{"id": "fixture-profile", "name": "Fixture voice", "ready": False,
                                       "fingerprint": "fixture-internal-only", "engine": "fixture-engine"}]
        shelf.bindings.return_value = {}
        shelf.binding.return_value = None
        self.studio.shelf = shelf
        names = {tool["name"] for tool in self.rpc("tools/list")["result"]["tools"]}
        self.assertTrue({"dex_shelf_library", "dex_shelf_listen", "dex_vox_scene_lines"} <= names)
        self.assertTrue({"dex_shelf_approve", "dex_shelf_bind", "dex_shelf_design", "dex_shelf_tiger_bind"}.isdisjoint(names))
        for unknown in ("dex_shelf_approve", "dex_shelf_bind", "dex_vox_talk_history", "dex_vox_list_recordings"):
            self.assertEqual(self.call(unknown)["error"]["code"], -32602)
        self.assertEqual(self.post({"reviewed": True}, path="/api/shelf/bind")[0], 403)
        shelf.bind.assert_not_called()
        shelf.approve.assert_not_called()
        selected = self.call("dex_vox_scene_lines", scene_id=scene)["result"]["structuredContent"]
        self.assertEqual(selected, {"scene_id": scene, "lines": [{"line_id": line, "speaker": "codec", "selected": imported}]})
        self.assertTrue(self.call("dex_vox_wav_chunk", render_id=imported, index=0)["result"]["isError"])
        self.assertTrue(self.call("dex_vox_render_line", line_id=line, text="Review is required.",
                                  render_id="fixture-unreviewed", expected=imported)["result"]["isError"])
        self.assertEqual(self.studio.pending(), [])
        self.studio.renderer.assert_not_called()
        summary = self.call("dex_shelf_library")["result"]["structuredContent"]
        self.assertEqual(summary, {"profiles": [{"id": "fixture-profile", "name": "Fixture voice", "ready": False}],
                                   "readiness": {}})
        self.assertEqual(self.rpc("resources/list")["result"]["resources"][0]["uri"], WIDGET)
        self.assertEqual(self.rpc("resources/read", {"uri": "fixture-private://talk"})["error"]["code"], -32602)

    def test_explicit_audition_grants_scope_audio_and_retry_does_not_extend_expiry(self):
        checksum = sha256(AUDIO).hexdigest()
        shelf = Mock()
        shelf.candidate.return_value = {"id": checksum, "status": "complete", "take": {"sha": checksum}}
        shelf.audio.return_value = AUDIO
        self.studio.shelf = shelf
        scope = {"profile_id": "fixture-profile", "round_id": "fixture-round", "artifact_id": "fixture.wav"}
        with patch("cast_desk.server.monotonic", return_value=100) as clock:
            # A digest is metadata, not a connector playback capability.
            out = self.call("dex_vox_wav_chunk", render_id=checksum, index=0)["result"]
            self.assertTrue(out["isError"])
            shelf.audio.assert_not_called()
            issued = self.call("dex_shelf_listen", **scope)["result"]["structuredContent"]
            self.assertNotEqual(issued["id"], checksum)
            self.assertEqual(issued["take"], {"sha": checksum})
            clock.return_value += 100
            again = self.call("dex_shelf_listen", **scope)["result"]["structuredContent"]
            self.assertEqual(again, issued)
            frame = self.call("dex_vox_wav_chunk", render_id=issued["id"], index=0)["result"]
            self.assertEqual(b64decode(frame["_meta"]["chunk"]["b64"]), AUDIO)
            self.assertNotIn("_meta", frame["content"][0])
            self.assertNotIn("structuredContent", frame)
            shelf.audio.return_value = canonical_wav(b"\x03\x04" * 4000)
            self.assertTrue(self.call("dex_vox_wav_chunk", render_id=issued["id"], index=0)["result"]["isError"])
            shelf.audio.return_value = AUDIO
            clock.return_value = 100 + MCP_AUDITION_SECONDS
            self.assertTrue(self.call("dex_vox_wav_chunk", render_id=issued["id"], index=0)["result"]["isError"])
        shelf.bind.assert_not_called()
        shelf.approve.assert_not_called()

    def test_identical_explicit_render_retry_never_duplicates_or_returns_source_details(self):
        self.studio.test_voices = True
        args = dict(line_id="2", text="Explicit fixture request.", render_id="mcp-retry-fixture", expected=None)
        self.assertEqual(self.call("dex_vox_render_line", **args)["result"]["structuredContent"]["id"], args["render_id"])
        self.assertEqual(self.call("dex_vox_render_line", **args)["result"]["structuredContent"]["id"], args["render_id"])
        other = self.call("dex_vox_render_line", **{**args, "text": "Different requested content."})
        self.assertTrue(other["result"]["isError"])
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            receipt = self.call("dex_vox_render_status", render_id=args["render_id"])["result"]["structuredContent"]
            if receipt["status"] == "complete":
                break
            time.sleep(.02)
        self.assertEqual(receipt["status"], "complete")
        self.assertEqual(receipt["take"], {"id": args["render_id"], "sha": sha256(AUDIO).hexdigest(), "n": 4000})
        self.studio.renderer.assert_called_once()
        done = self.call("dex_vox_wav_chunk", render_id=args["render_id"], index=0)["result"]
        self.assertEqual(b64decode(done["_meta"]["chunk"]["b64"]), AUDIO)
        self.assertEqual(self.call("dex_vox_cancel_render", render_id=args["render_id"])["result"]["structuredContent"], receipt)
        self.assertEqual(self.studio.wav(args["render_id"]), AUDIO)

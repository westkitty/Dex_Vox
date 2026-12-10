"""Safety and round-trip assertions for the isolated ChatGPT transport fixture."""
import base64
import hashlib
import http.client
import io
import json
import os
import secrets
import subprocess
import sys
import unittest
import wave
from threading import Thread

from scripts.private_connector_fixture import build_server


class PrivateConnectorFixtureTest(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_urlsafe(32)
        self.server = build_server(0, self.key)
        thread = Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)
        thread.start()

    def request(self, method="POST", path="/mcp", rpc="tools/list", params=None,
                anonymous=False, extra=None, duplicate=False):
        with self.subTest(method=method, path=path, rpc=rpc):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
            try:
                body = json.dumps({"jsonrpc": "2.0", "method": rpc, "id": 1, "params": params or {}}).encode()
                conn.putrequest(method, path)
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
                if not anonymous:
                    conn.putheader("Authorization", "Bearer " + self.key)
                if duplicate:
                    conn.putheader("Authorization", "Bearer " + self.key)
                for key, value in (extra or {}).items():
                    conn.putheader(key, value)
                conn.endheaders(body)
                response = conn.getresponse()
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
            finally:
                conn.close()

    def test_cli_fixture_expires_without_a_client(self):
        run = subprocess.run(
            [sys.executable, "-m", "scripts.private_connector_fixture", "--ttl", "1"],
            env={**os.environ, "DEX_VOX_FIXTURE_KEY": self.key},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Fixture only:", run.stdout)
        self.assertIn("Fixture lease expired.", run.stdout)
        self.assertNotIn(self.key, run.stdout + run.stderr)

    def test_distinct_runs_cannot_reuse_a_stale_connection_receipt(self):
        with build_server(0, self.key) as second:
            call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "dex_vox_fixture_status", "arguments": {}}}
            _, first = self.request(rpc=call["method"], params=call["params"])
            a = first["result"]["structuredContent"]
            b = second.app.rpc(call)["result"]["structuredContent"]
            self.assertRegex(a.get("rehearsal_id", ""), r"^[0-9a-f]{12}$")
            self.assertRegex(b.get("rehearsal_id", ""), r"^[0-9a-f]{12}$")
            self.assertNotEqual(a["rehearsal_id"], b["rehearsal_id"])
            self.assertEqual(a["sha256"], b["sha256"])

    def test_fail_closed_and_no_app_routes(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        with self.assertRaises(ValueError):
            build_server(0, "")
        for rpc in ("initialize", "tools/list", "resources/read"):
            self.assertEqual(self.request(rpc=rpc, anonymous=True)[0], 401)
        self.assertEqual(self.request(duplicate=True)[0], 401)
        self.assertEqual(self.request(extra={"Origin": "https://example.invalid"})[0], 403)
        for method in ("GET", "POST"):
            for path in ("/api/cast", "/api/shelf/bind", "/audio/example", "/"):
                self.assertEqual(self.request(method=method, path=path)[0], 404)

    def test_named_voice_check_and_exact_synthetic_playable_artifact(self):
        _, hello = self.request(rpc="initialize", params={"protocolVersion": "2025-11-25"})
        self.assertEqual(hello["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(hello["result"]["serverInfo"]["name"], "dex-vox-connector-fixture")
        _, tools = self.request()
        self.assertEqual([x["name"] for x in tools["result"]["tools"]], ["dex_vox_fixture_status"])
        self.assertTrue(tools["result"]["tools"][0]["annotations"]["readOnlyHint"])
        for name in ("dex_shelf_design", "dex_shelf_bind", "dex_vox_render_line", "dex_vox_wav_chunk"):
            _, forbidden = self.request(rpc="tools/call", params={"name": name, "arguments": {}})
            self.assertIn("error", forbidden)
        _, tool = self.request(rpc="tools/call", params={"name": "dex_vox_fixture_status", "arguments": {}})
        status = tool["result"]["structuredContent"]
        schema = tools["result"]["tools"][0]["outputSchema"]
        self.assertIs(schema["additionalProperties"], False)
        self.assertEqual(set(schema["required"]), {"label", "status", "synthetic", "uri", "sha256", "rehearsal_id"})
        self.assertEqual(set(status), set(schema["required"]))
        for field, value in status.items():
            spec = schema["properties"][field]
            if "const" in spec:
                self.assertEqual(value, spec["const"])
            else:
                self.assertRegex(value, spec["pattern"])
        self.assertEqual(status["label"], "Calibration Lantern 731")
        self.assertIs(status["synthetic"], True)
        _, catalog = self.request(rpc="resources/list")
        self.assertEqual([x["uri"] for x in catalog["result"]["resources"]], [status["uri"]])
        _, resource = self.request(rpc="resources/read", params={"uri": status["uri"]})
        data = resource["result"]["contents"][0]
        self.assertEqual(data["mimeType"], "audio/wav")
        raw = base64.b64decode(data["blob"], validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), status["sha256"])
        with wave.open(io.BytesIO(raw)) as clip:
            self.assertEqual((clip.getnchannels(), clip.getsampwidth(), clip.getframerate()), (1, 2, 16000))
            self.assertEqual(clip.getnframes(), 6400)
            self.assertGreater(len(set(clip.readframes(6400))), 8)
        _, invalid = self.request(rpc="resources/read", params={"uri": "file:///anything"})
        self.assertIn("error", invalid)

"""Silent text uses the host broker, verifies the exact model and never sends audio."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import time
from urllib.request import Request
import unittest
from unittest.mock import patch

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.model_stream import stream_chat

MODEL = "fixture:latest"
DIGEST = "1" * 64


@contextmanager
def broker(turn_catalog):
    catalog_reads = 0
    requests = []
    original = Request

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, result, status=200, ndjson=False):
            body = json.dumps(result).encode() + (b"\n" if ndjson else b"")
            self.send_response(status)
            self.send_header("Content-Type", "application/x-ndjson" if ndjson else "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            nonlocal catalog_reads
            requests.append((self.path, None))
            if self.path != "/api/tags":
                return self.respond({}, 404)
            catalog_reads += 1
            # The first two reads admit the session. Script the broker outage
            # between a successful admission and the first actual Send text.
            row = turn_catalog(catalog_reads - 3) if catalog_reads > 2 else DIGEST
            if type(row) is int:
                return self.respond({"error": "Must not reach the browser"}, row)
            self.respond({"models": [{"name": MODEL, "digest": row}]})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, data))
            if self.path == "/api/show" and data == {"model": MODEL}:
                return self.respond({"capabilities": ["completion"]})
            if self.path == "/api/chat":
                return self.respond({"message":{"content":"The receipt is intact."},"done":True}, ndjson=True)
            self.respond({}, 404)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()

        def on_fixture(url, *args, **kwargs):
            assert url.startswith("http://127.0.0.1:11434/api/")
            return original(url.replace(":11434/", f":{server.server_port}/", 1), *args, **kwargs)

        def connect(host, port, **kwargs):
            assert (host, port) == ("127.0.0.1", 11434)
            return HTTPConnection(host, server.server_port, **kwargs)

        try:
            with patch("cast_desk.live.Request", side_effect=on_fixture):
                yield requests, connect
        finally:
            server.shutdown()
            thread.join(1)


class TextHostBroker(unittest.TestCase):
    def turn(self, catalog):
        with broker(catalog) as (requests, connect):
            def no_audio(*args, **kwargs):
                self.fail("Text-only chat touched an audio engine.")

            ports = LiveEnginePorts(no_audio, lambda payload, stop: stream_chat(payload, stop, connect=connect), no_audio)
            desk = LiveDesk(LiveBackend(None, "fixture", None, engines=ports))
            try:
                result = desk.start("dexgpt", no_history=True, text_only=True)
                self.assertTrue(result["text_only"])
                self.assertEqual(result["model"], MODEL)
                session = desk.get(result["session"])
                session.submit_text("Check the receipt.")
                cursor, events = 0, []
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    page = session.poll(cursor, .1)
                    cursor = page["cursor"]
                    events += page["events"]
                    if any(x["type"] in ("error", "transcript", "audio") for x in events):
                        return events, list(requests)
                self.fail("Text turn did not complete.")
            finally:
                desk.shutdown()

    def test_transient_catalog_outage_recovers_without_duplicating_the_chat(self):
        events, requests = self.turn(lambda n: 503 if n == 0 else DIGEST)
        self.assertEqual(events[-1]["type"], "transcript")
        self.assertEqual(events[-1]["reply"], "The receipt is intact.")
        self.assertEqual([path for path, _ in requests],
                         ["/api/tags","/api/show","/api/tags","/api/tags","/api/tags","/api/chat"])
        self.assertEqual(requests[-1][1]["model"], MODEL)
        self.assertEqual(requests[-1][1]["messages"][-1], {"role":"user","content":"Check the receipt."})

    def test_recovered_catalog_changed_or_unavailable_does_not_infer(self):
        for recovered in ("2" * 64, 503):
            with self.subTest(recovered=recovered):
                events, requests = self.turn(lambda n: 503 if n == 0 else recovered)
                self.assertEqual(events[-1]["type"], "error")
                self.assertNotIn("Must not reach", events[-1]["detail"])
                self.assertEqual([path for path, _ in requests],
                                 ["/api/tags","/api/show","/api/tags","/api/tags","/api/tags"])

    def test_permanent_catalog_error_does_not_retry_or_infer(self):
        events, requests = self.turn(lambda n: 404)
        self.assertEqual(events[-1]["type"], "error")
        self.assertEqual([path for path, _ in requests],
                         ["/api/tags","/api/show","/api/tags","/api/tags"])

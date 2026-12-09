import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import unittest
from unittest.mock import patch

from scripts import voice_paired_text_smoke as smoke

BUILD = "1" * 40
TOKEN = "2" * 32


class SmokeTests(unittest.TestCase):
    def journey(self, *, update=None):
        calls = []
        responses = {
            "health": {"app": "Dex Vox", "build": BUILD, "protocol": 1, "synthetic": False},
            "release-occupancy": dict.fromkeys(smoke._OCCUPANCY, 0),
            "live/models": {"default": "fixture", "installed": ["fixture"]},
            "live/start": {"session": TOKEN, "text_only": True, "no_history": True, "model": "fixture"},
            "live/text": {"turn": 1},
            "live/poll": {"cursor": 2, "closed": False, "events": [
                {"type": "thinking", "turn": 1},
                {"type": "transcript", "turn": 1, "input": smoke._PROMPT, "reply": "sample secret reply"},
            ]},
            "live/close": {"closed": True, "receipt": "not included"},
        }
        if update:
            responses.update(update)
        def call(path, data=None, **kwargs):
            calls.append((path, data))
            return responses[path]
        return call, calls

    def test_happy_path_reports_no_content(self):
        call, calls = self.journey()
        result = smoke.run(BUILD, call)
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["text_reply"])
        self.assertFalse(result["mic_or_speaker_tested"])
        self.assertNotIn("sample secret reply", json.dumps(result))
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertEqual(calls[3], ("live/start", {"speaker": "dexgpt", "text_only": True,
                                                 "no_history": True, "model": "fixture"}))
        self.assertEqual(calls[-1], ("live/close", {"session": TOKEN}))

    def test_idle_and_exact_release_guards(self):
        for path, wrong, expected in [
            ("health", {"build": "3" * 40}, 1),
            ("release-occupancy", {"open_sessions": 0}, 2),
            ("live/models", {"default": "missing", "installed": ["fixture"]}, 3),
        ]:
            with self.subTest(path=path):
                call, calls = self.journey(update={path: wrong})
                with self.assertRaises(smoke.SmokeError):
                    smoke.run(BUILD, call)
                self.assertEqual(len(calls), expected)
        busy = {**dict.fromkeys(smoke._OCCUPANCY, 0), "open_sessions": 1}
        call, calls = self.journey(update={"release-occupancy": busy})
        self.assertFalse(smoke.run(BUILD, call)["submitted"])
        self.assertEqual(len(calls), 2)

    def test_does_not_submit_without_no_history_and_closes_on_all_errors(self):
        started = {"session": TOKEN, "text_only": True, "no_history": False, "model": "fixture"}
        audio = {"type": "audio", "turn": 1, "wav": "never logged"}
        for updates, forbidden in [
            ({"live/start": started}, "live/text"),
            ({"live/poll": {"cursor": 1, "closed": False, "events": [audio]}}, "live/utterance"),
        ]:
            call, calls = self.journey(update=updates)
            with self.assertRaises(smoke.SmokeError):
                smoke.run(BUILD, call)
            self.assertNotIn(forbidden, [p for p, _ in calls])
            self.assertEqual(calls[-1], ("live/close", {"session": TOKEN}))

    def test_redirect_stops_before_contacting_target(self):
        log = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                log.append(self.path)
                if self.path == "/health":
                    self.send_response(302)
                    self.send_header("Location", "/not-permitted")
                else:
                    self.send_response(200)
                self.end_headers()
            def log_message(self, *_args):
                pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
            worker.start()
            try:
                with patch.object(smoke, "_BASE", f"http://127.0.0.1:{server.server_port}/"):
                    with self.assertRaisesRegex(smoke.SmokeError, "redirect"):
                        smoke.local_request("health")
                self.assertEqual(log, ["/health"])
            finally:
                server.shutdown()
                worker.join(2)

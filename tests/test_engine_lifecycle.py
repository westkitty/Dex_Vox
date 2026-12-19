"""Synthetic fixtures for exact, already-resident Ollama runner reuse."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
from threading import Event, Thread
from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request

from cast_desk.engine_lifecycle import resident_seconds
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.server import App
from cast_desk.studio import Problem, Studio
from test_mcp_permissions import broker


MODEL = "fixture:latest"
DIGEST = "8" * 64
NOW = datetime(2031, 2, 7, 22, 0, tzinfo=UTC)


def record(**changes):
    return {"name": MODEL, "model": MODEL, "digest": DIGEST, "context_length": 2048,
            "expires_at": (NOW + timedelta(seconds=89)).isoformat(), **changes}


class ResidentProofTest(unittest.TestCase):
    def check(self, *rows):
        return resident_seconds({"models": list(rows)}, MODEL, DIGEST, context=2048, now=NOW)

    def test_requires_exact_name_pin_context_and_enough_time(self):
        self.assertEqual(self.check(record()), 89)
        self.assertEqual(self.check(record(digest="sha256:" + DIGEST)), 89)
        unproven = (
            record(name="another:latest"),
            record(model="other:latest"),
            record(digest="7" * 64),
            record(context_length=4096),
            record(context_length="2048"),
            record(expires_at=(NOW + timedelta(seconds=84.99)).isoformat()),
            record(expires_at=NOW.replace(tzinfo=None).isoformat()),
            record(expires_at="not-a-time"),
            record(expires_at=None),
            record(details={"remote_host": "fixture"}),
            record(remote_model="fixture"),
        )
        for row in unproven:
            with self.subTest(row=row):
                self.assertIsNone(self.check(row))
        self.assertIsNone(self.check(record(), record()))
        self.assertIsNone(self.check(record(), record(digest="9" * 64)))
        self.assertIsNone(resident_seconds({"models": "unusable"}, MODEL, DIGEST, context=2048, now=NOW))


class ExistingLivePreparationTest(unittest.TestCase):
    def setUp(self):
        self.generations = 0
        self.resident = []
        self.pin = DIGEST
        self.catalog_requests = 0
        self.engine_calls = Mock(side_effect=AssertionError("Prepare must not open an inference turn or audio"))
        self.backend = LiveBackend(Mock(), MODEL, None, engines=LiveEnginePorts(
            self.engine_calls, self.engine_calls, self.engine_calls))
        self.backend.ollama = Mock(side_effect=self.api)
        self.desk = LiveDesk(self.backend, synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def api(self, path, data=None, timeout=4):
        if path == "/api/tags":
            self.catalog_requests += 1
            return {"models": [{"name": MODEL, "digest": self.pin}]}
        if path == "/api/show":
            return {"capabilities": ["completion"]}
        if path == "/api/ps":
            return {"models": self.resident}
        if path == "/api/generate":
            self.generations += 1
            self.assertEqual(data, {"model": MODEL, "keep_alive": "90s", "stream": False,
                                   "options": {"num_ctx": 2048}})
            self.resident = [record(expires_at=(datetime.now(UTC) + timedelta(seconds=90)).isoformat())]
            return {}
        self.fail("Unexpected local model operation " + path)

    def test_repeat_prepare_reuses_verified_runner_without_resubmitting_or_renewing(self):
        first = self.desk.prepare_model(MODEL)
        expiry = self.resident[0]["expires_at"]
        second = self.desk.prepare_model(MODEL, inference_preset="quick")
        self.assertEqual(first["loaded"], MODEL)
        self.assertTrue(second["reused"])
        self.assertEqual(second["loaded"], MODEL)
        self.assertGreaterEqual(second["idle_seconds"], 85)
        self.assertLessEqual(second["idle_seconds"], first["idle_seconds"])
        self.assertEqual(second["inference_options"]["num_ctx"], 2048)
        self.assertEqual(second["inference_options"]["num_predict"], 56)
        self.assertEqual(self.generations, 1)
        self.assertEqual(self.resident[0]["expires_at"], expiry)
        self.assertEqual(self.desk.release_occupancy()["model_preparations"], 0)
        self.engine_calls.assert_not_called()

    def test_legacy_or_conflicting_residency_uses_original_checked_preload(self):
        for incomplete in ({"name": MODEL}, record(context_length=4096), record(digest="7" * 64),
                           record(expires_at=(datetime.now(UTC) + timedelta(seconds=20)).isoformat())):
            with self.subTest(record=incomplete):
                self.resident = [incomplete]
                number = self.generations
                confirmation = self.desk.prepare_model(MODEL)
                self.assertEqual(self.generations, number + 1)
                self.assertFalse(confirmation.get("reused", False))

    def test_explicit_preload_rejects_contradictory_residency(self):
        api = self.api
        for rows in (
            [record(digest="7" * 64)],
            [record(context_length=4096)],
            [record(model="other:latest")],
            [record(remote_host="fixture")],
            [record(), record()],
        ):
            with self.subTest(rows=rows):
                self.resident = []

                def conflicting(path, data=None, timeout=4):
                    if path == "/api/generate":
                        answer = api(path, data, timeout)
                        self.resident = rows
                        return answer
                    return api(path, data, timeout)

                self.backend.ollama.side_effect = conflicting
                with self.assertRaisesRegex(Problem, "did not confirm a warm model"):
                    self.desk.prepare_model(MODEL)
                self.assertEqual(self.desk.release_occupancy()["model_preparations"], 0)
        self.engine_calls.assert_not_called()

    def test_inconclusive_passive_probe_does_not_prevent_explicit_preparation(self):
        api = self.api

        def slow(path, data=None, timeout=4):
            if path == "/api/ps" and timeout < 1:
                raise Problem("Passive check timed out.")
            return api(path, data, timeout)

        self.backend.ollama.side_effect = slow
        self.assertEqual(self.desk.prepare_model(MODEL)["loaded"], MODEL)
        self.assertEqual(self.generations, 1)
        self.engine_calls.assert_not_called()

    def test_reuse_refuses_catalog_pin_changed_after_passive_confirmation(self):
        self.resident = [record(expires_at=(datetime.now(UTC) + timedelta(seconds=90)).isoformat())]
        api = self.api

        def changed(path, data=None, timeout=4):
            result = api(path, data, timeout)
            if path == "/api/ps":
                self.pin = "9" * 64
            return result

        self.backend.ollama.side_effect = changed
        with self.assertRaisesRegex(Problem, "local model changed"):
            self.desk.prepare_model(MODEL)
        self.assertEqual(self.generations, 0)
        self.assertEqual(self.desk.release_occupancy()["model_preparations"], 0)


class ModelPreloadPinHttpTest(unittest.TestCase):
    """Real HTTP request admission and deterministic local broker metadata changes."""

    def setUp(self):
        home=self.enterContext(TemporaryDirectory())
        self.studio=Studio(home,test_voices=True)
        self.app=App(self.studio,model=MODEL)
        self.addCleanup(self.app.close)
        self.backend=self.app.live.backend
        self.engine=Mock(side_effect=AssertionError("A local preload must not move voice or transcript data."))
        self.backend.engines=LiveEnginePorts(self.engine,self.engine,self.engine)
        self.backend.ollama=Mock(side_effect=self.broker_reply)
        self.port=self.enterContext(broker(self.app))
        self.pin=DIGEST
        self.loaded=None
        self.generation_pins=[]
        self.entered=Event()
        self.unblock=Event()
        self.hold_path=None

    def broker_reply(self, path, data=None, timeout=4):
        if path=="/api/tags":
            return {"models":[{"name":MODEL,"digest":self.pin}]}
        if path=="/api/show":
            return {"capabilities":["completion"]}
        if path==self.hold_path:
            self.hold_path=None
            prior=self.pin
            self.entered.set()
            if not self.unblock.wait(4):
                raise AssertionError("A fixture request was not released.")
        else:
            prior=self.pin
        if path=="/api/generate":
            self.assertEqual(data,{"model":MODEL,"keep_alive":"90s","stream":False,
                                   "options":{"num_ctx":2048}})
            self.generation_pins.append(prior)
            self.loaded=record(digest=prior,expires_at=(datetime.now(UTC)+timedelta(seconds=90)).isoformat())
            return {}
        if path=="/api/ps":
            return {"models":[self.loaded] if self.loaded else []}
        self.fail("Unexpected broker operation "+path)

    def post(self, path, data, *, status=200):
        conn=HTTPConnection("127.0.0.1",self.port,timeout=5)
        try:
            conn.request("POST","/api/"+path,json.dumps(data),
                         {"Content-Type":"application/json","X-Dex-Vox":"desk"})
            response=conn.getresponse()
            body=json.loads(response.read())
            self.assertEqual(response.status,status,body)
            return body
        finally:
            conn.close()

    def exercise_stale_preparation(self, blocked_path, expected_preloads):
        self.hold_path=blocked_path
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending=workers.submit(self.post,"live/prepare-model",{"model":MODEL},status=400)
            try:
                self.assertTrue(self.entered.wait(2),"first request reaches the selected broker pause")
                occupancy=self.post("release-occupancy",{})
                self.assertEqual(occupancy,{"open_sessions":0,"model_preparations":1,"pronunciation_rehearsals":0})
                concurrent_prepare=self.post("live/prepare-model",{"model":MODEL},status=400)
                self.assertIn("already loading",concurrent_prepare["error"])
                voice=self.post("live/start",{"speaker":"codec","text_only":True},status=400)
                self.assertIn("still loading",voice["error"])
                self.pin="9"*64
            finally:
                self.unblock.set()
            refusal=pending.result(timeout=4)
        self.assertIn("local model changed",refusal["error"])
        self.assertIn("Refresh installed models",refusal["error"])
        self.assertNotIn("loaded",refusal)
        self.assertEqual(self.generation_pins,expected_preloads)
        self.assertEqual(self.post("release-occupancy",{})["model_preparations"],0)

        confirmed=self.post("live/prepare-model",{"model":MODEL})
        self.assertEqual(confirmed["loaded"],MODEL)
        self.assertFalse(confirmed.get("reused",False))
        self.assertEqual(self.generation_pins,[*expected_preloads,self.pin])
        expiry=self.loaded["expires_at"]
        reused=self.post("live/prepare-model",{"model":MODEL,"inference_preset":"quick"})
        self.assertTrue(reused["reused"])
        self.assertEqual(reused["inference_options"]["num_predict"],56)
        self.assertEqual(self.generation_pins,[*expected_preloads,self.pin])
        self.assertEqual(self.loaded["expires_at"],expiry)
        self.assertEqual(self.post("release-occupancy",{})["model_preparations"],0)
        started=self.post("live/start",{"speaker":"codec","text_only":True})
        self.assertEqual(started["model"],MODEL)
        self.assertIs(self.post("live/close",{"session":started["session"]})["closed"],True)
        self.engine.assert_not_called()

    def test_do_not_preload_when_catalog_changes_during_passive_miss(self):
        self.exercise_stale_preparation("/api/ps",[])

    def test_do_not_claim_ready_when_catalog_changes_during_requested_preload(self):
        self.exercise_stale_preparation("/api/generate",[DIGEST])

    def test_explicit_preload_waits_for_closed_conversation_worker_to_drain(self):
        entered, release = Event(), Event()
        stop_signals = []

        def inference(request, stop):
            stop_signals.append(stop)
            entered.set()
            if not release.wait(4):
                raise AssertionError("The held synthetic turn was not released.")
            yield "A retired turn must not be delivered."

        self.backend.engines=LiveEnginePorts(self.engine, inference, self.engine)
        token=self.post("live/start",{"speaker":"codec","text_only":True,"no_history":True})["session"]
        session=self.app.live.get(token)
        try:
            self.post("live/text",{"session":token,"text":"Synthetic foreground turn."})
            self.assertTrue(entered.wait(2),"actual live HTTP turn did not start")
            self.assertIs(self.post("live/close",{"session":token})["closed"],True)
            self.assertTrue(stop_signals[0].is_set())
            self.assertFalse(session.worker_idle.is_set())
            self.assertEqual(self.post("release-occupancy",{}),
                             {"open_sessions":1,"model_preparations":0,"pronunciation_rehearsals":0})
            self.backend.ollama.reset_mock()
            blocked=self.post("live/prepare-model",{"model":MODEL},status=400)
            self.assertIn("conversation is still closing",blocked["error"])
            self.assertIn("Try again",blocked["error"])
            self.assertNotIn("loaded",blocked)
            self.backend.ollama.assert_not_called()
            self.assertEqual(self.generation_pins,[])
        finally:
            release.set()
        self.assertTrue(session.worker_idle.wait(2))
        self.assertEqual(self.post("release-occupancy",{}),
                         {"open_sessions":0,"model_preparations":0,"pronunciation_rehearsals":0})
        self.assertEqual(self.generation_pins,[],"foreground drain must never retry preparation automatically")
        self.assertIn("expired",self.post("live/diagnostics",{"session":token},status=400)["error"])
        ready=self.post("live/prepare-model",{"model":MODEL})
        self.assertEqual(ready["loaded"],MODEL)
        self.assertEqual(self.generation_pins,[DIGEST])
        self.engine.assert_not_called()

    def test_explicit_preload_waits_through_retired_tokens_synchronous_cleanup(self):
        entered, release = Event(), Event()
        token=self.post("live/start",{"speaker":"codec","text_only":True,"no_history":True})["session"]
        session=self.app.live.get(token)
        close=session.close

        def held_close():
            entered.set()
            if not release.wait(4):
                raise AssertionError("The held synchronous cleanup was not released.")
            return close()

        with patch.object(session,"close",side_effect=held_close), ThreadPoolExecutor(max_workers=1) as pool:
            closing=pool.submit(self.post,"live/close",{"session":token})
            try:
                self.assertTrue(entered.wait(2))
                self.assertIn("expired",self.post("live/diagnostics",{"session":token},status=400)["error"])
                self.backend.ollama.reset_mock()
                blocked=self.post("live/prepare-model",{"model":MODEL},status=400)
                self.assertIn("conversation is still closing",blocked["error"])
                self.backend.ollama.assert_not_called()
                self.assertEqual(self.generation_pins,[])
            finally:
                release.set()
            self.assertIs(closing.result(timeout=3)["closed"],True)
        self.assertEqual(self.generation_pins,[])
        self.assertEqual(self.post("live/prepare-model",{"model":MODEL})["loaded"],MODEL)
        self.assertEqual(self.generation_pins,[DIGEST])
        self.engine.assert_not_called()

    def test_http_busy_or_unverifiable_warm_broker_requires_explicit_retry(self):
        """Use two actual loopback HTTP services; no Ollama process, model, or samples."""
        options={"model":MODEL,"inference_preset":"extended"}
        pending={"outcome":503,"loaded":False}
        generations=[]

        class FixtureOllama(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def respond(self, status, value):
                body=json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path=="/api/tags":
                    return self.respond(200,{"models":[{"name":MODEL,"digest":DIGEST}]})
                if self.path=="/api/ps":
                    if pending["loaded"] and pending["outcome"]=="bad_receipt":
                        return self.respond(200,[{"private_fixture":"untrusted receipt contents"}])
                    return self.respond(200,{"models":[{"name":MODEL}] if pending["loaded"] else []})
                return self.respond(404,{})

            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path=="/api/show":
                    return self.respond(200,{"capabilities":["completion"]})
                if self.path=="/api/generate":
                    generations.append(payload)
                    if isinstance(pending["outcome"],int):
                        return self.respond(pending["outcome"],{"error":"private fixture machine details"})
                    pending["loaded"]=True
                    return self.respond(200,{})
                return self.respond(404,{})

        fake=self.enterContext(ThreadingHTTPServer(("127.0.0.1",0),FixtureOllama))
        thread=Thread(target=fake.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,2)
        self.addCleanup(fake.shutdown)
        def local_request(url,*args,**kwargs):
            self.assertTrue(url.startswith("http://127.0.0.1:11434/"))
            return Request(url.replace("127.0.0.1:11434",f"127.0.0.1:{fake.server_port}",1),*args,**kwargs)

        self.backend.ollama=LiveBackend.ollama.__get__(self.backend)
        with patch("cast_desk.live.Request",side_effect=local_request):
            for outcome in (503, 429, 507, "bad_receipt"):
                with self.subTest(outcome=outcome):
                    pending.update(outcome=outcome,loaded=False)
                    before=len(generations)
                    failed=self.post("live/prepare-model",options,status=400)
                    self.assertEqual(len(generations),before+1,"no automatic retry or alternative model")
                    self.assertNotIn("loaded",failed)
                    self.assertNotIn("private fixture",failed["error"])
                    if isinstance(outcome,int):
                        self.assertIn("busy or short on resources",failed["error"])
                        self.assertIn("try Load selected model again",failed["error"])
                    else:
                        self.assertIn("could not verify the loaded model",failed["error"])
                        self.assertIn("try Load selected model again",failed["error"])
                    self.assertEqual(self.post("release-occupancy",{})["model_preparations"],0)

            pending.update(outcome="healthy",loaded=False)
            ready=self.post("live/prepare-model",options)
            self.assertEqual(ready["loaded"],MODEL)
            self.assertEqual(ready["inference_preset"],"extended")
            self.assertEqual(ready["inference_options"],{"num_ctx":2048,"num_predict":160})
        self.assertEqual(generations,[{"model":MODEL,"keep_alive":"90s","stream":False,
                                       "options":{"num_ctx":2048}}]*5)
        self.assertEqual(self.backend.model,MODEL)
        self.engine.assert_not_called()

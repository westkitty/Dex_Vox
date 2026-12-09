"""Focused loopback fixture; no microphone, TTS model or participant data."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic, sleep
from unittest import TestCase
from uuid import uuid4

from cast_desk.shelf import Shelf
from cast_desk.spoken_roundtable_api import PCM_LIMIT, ROUND_TABLE_BODY_LIMIT, SpokenRoundtableAPI, _pcm
from cast_desk.studio import Problem, Studio
from test_mcp_permissions import broker
from test_spoken_roundtable import FixtureTransport


PCM = b"\x01\0" * 4000
SPEAKERS = ["codec", "projector"]


class _HTTP:
    def __init__(self, route):
        self.route = route

    def routes(self, path, payload):
        prefix = "/api/spoken-roundtable/"
        if not path.startswith(prefix):
            raise Problem("Unexpected fixture route.")
        return self.route(path.removeprefix(prefix), payload)


class SpokenRoundtableAPIHTTPTest(TestCase):
    def setUp(self):
        self.studio = Studio(self.enterContext(TemporaryDirectory()))
        self.fx = FixtureTransport()
        self.studio.shelf = Shelf(self.studio, 21345, request=self.fx)
        for speaker in SPEAKERS:
            name = "fixture-" + speaker
            self.studio.shelf.bind(speaker, name, self.fx.profiles[name]["fingerprint"], True)
        self.owner = Lock()
        self.entered = Event()
        self.unblock = Event()
        self.hold_recognizer = False
        self.decode_fails = False
        self.inputs = []
        self.now = 100
        self.api = SpokenRoundtableAPI(self.studio, admission=self.admission,
                                      recognize=self.recognize, clock=lambda: self.now)
        self.addCleanup(self.api.shutdown)
        self.port = self.enterContext(broker(_HTTP(self.api.routes)))

    @contextmanager
    def admission(self):
        if not self.owner.acquire(blocking=False):
            raise Problem("Another foreground activity is active.")
        try:
            yield
        finally:
            self.owner.release()

    def recognize(self, pcm, stop):
        self.inputs.append((pcm, stop))
        self.entered.set()
        if self.hold_recognizer and not self.unblock.wait(3):
            raise AssertionError("fixture didn't release recognition")
        if self.decode_fails:
            raise RuntimeError("private fixture diagnostic")
        return "An unedited private draft."

    def post(self, action, *, status=200, **payload):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/spoken-roundtable/" + action, json.dumps(payload),
                         {"Content-Type": "application/json", "X-Dex-Vox": "desk"})
            reply = conn.getresponse()
            body = json.loads(reply.read())
            self.assertEqual(reply.status, status, body)
            return body
        finally:
            conn.close()

    def prepare(self, token, **changes):
        args = {"round": token, "speakers": SPEAKERS, "limit": 2, "acknowledged": True}
        status = changes.pop("status", 200)
        return self.post("prepare", status=status, **{**args, **changes})

    def cue(self, token, speaker, **changes):
        args = {"round": token, "pcm": base64.b64encode(PCM).decode(), "speaker": speaker}
        status = changes.pop("status", 200)
        return self.post("cue", status=status, **{**args, **changes})

    def state(self, token, state):
        until = monotonic() + 2
        while monotonic() < until:
            result = self.post("status", round=token)
            if result["state"] == state:
                return result
            sleep(.015)
        self.assertEqual(result["state"], state)

    def offer(self, token, participant):
        draft = self.cue(token, participant)
        gen = draft["generation"]
        self.assertEqual(draft["state"], "review")
        self.assertEqual(draft["text"], "An unedited private draft.")
        self.assertNotIn("text", self.post("status", round=token))
        self.post("render", round=token, generation=gen, text="I reviewed this exact cue.")
        self.state(token, "output_ready")
        offer = self.post("claim", round=token, generation=gen)
        self.assertEqual(offer["speaker"], participant)
        self.assertEqual(len(base64.b64decode(offer["wav"])), 44 + 2 * offer["samples"])
        self.assertEqual(sha256(base64.b64decode(offer["wav"])).hexdigest(), offer["sha256"])
        self.post("claim", round=token, generation=gen, status=400)
        return {key: offer[key] for key in ("round", "generation", "samples", "sha256")}

    def test_explicit_prepare_exact_review_and_two_one_use_playback_receipts(self):
        token = str(uuid4())
        self.assertGreater(ROUND_TABLE_BODY_LIMIT, (PCM_LIMIT + 2) // 3 * 4)
        self.prepare(token, acknowledged=False, status=400)
        self.cue(token, "codec", status=400)
        ready = self.prepare(token)
        self.assertEqual(ready, {"round": token, "state": "ready", "next": "codec", "played": 0, "generation": 0})
        self.assertEqual(self.inputs, [])
        self.assertTrue(self.owner.locked())
        self.cue(token, "projector", status=400)
        self.cue(token, "codec", pcm="🚫", status=400)
        # The generic fixture HTTP handler is capped at 16 KB; the production
        # route owns its separate exact content-length limit. Test the service's
        # decoded upper boundary here rather than calling the generic handler.
        with self.assertRaisesRegex(Problem, "eight seconds"):
            _pcm(base64.b64encode(bytes(PCM_LIMIT+2)).decode())
        self.assertEqual(self.inputs, [])
        first = self.offer(token, "codec")
        self.assertEqual(len(self.inputs), 1)
        self.cue(token, "projector", status=400)
        self.post("heard", status=400, **{**first, "samples": first["samples"] + 1})
        self.assertEqual(self.post("status", round=token)["played"], 0)
        ready = self.post("heard", **first)
        self.assertEqual((ready["next"], ready["played"]), ("projector", 1))
        self.post("heard", status=400, **first)
        second = self.offer(token, "projector")
        self.post("interrupt", round=token, generation=first["generation"], status=400)
        self.assertEqual((self.post("heard", **second)["state"]), "complete")
        self.assertFalse(self.api.busy())
        self.assertFalse(self.owner.locked())
        self.assertEqual(self.post("status", round=token)["played"], 2)
        self.assertEqual([request["profile_id"] for request in self.fx.submitted],
                         ["fixture-codec", "fixture-projector"])
        self.assertNotIn("unedited", str(self.fx.submitted))

    def test_close_while_recognizer_is_running_holds_admission_until_worker_retires(self):
        token, other = str(uuid4()), str(uuid4())
        self.prepare(token)
        self.hold_recognizer = True
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.cue, token, "codec", status=400)
            try:
                self.assertTrue(self.entered.wait(2))
                closed = self.post("close", round=token)
                self.assertEqual(closed["state"], "draining")
                self.post("drained", round=token, generation=closed["generation"])
                self.prepare(other, status=400)
                self.assertTrue(self.owner.locked())
                self.assertTrue(self.inputs[0][1].is_set())
            finally:
                self.unblock.set()
            self.assertNotIn("private draft", pending.result(timeout=3)["error"])
        self.assertEqual(self.state(token, "closed")["played"], 0)
        self.assertFalse(self.owner.locked())
        self.assertEqual(self.fx.submitted, [])
        self.prepare(other)
        self.assertEqual(self.post("close", round=other)["state"], "closed")

    def test_expired_offered_output_retains_lane_until_explicit_drain(self):
        token, other = str(uuid4()), str(uuid4())
        self.prepare(token)
        receipt = self.offer(token, "codec")
        self.now += 121
        self.assertEqual(self.state(token, "draining")["generation"], receipt["generation"])
        self.post("heard", status=400, **receipt)
        self.prepare(other, status=400)
        self.post("drained", round=token, generation=receipt["generation"] - 1, status=400)
        self.assertTrue(self.owner.locked())
        self.assertEqual(self.post("drained", round=token, generation=receipt["generation"])["state"], "closed")
        self.assertEqual(self.post("close", round=token)["state"], "closed")
        self.assertFalse(self.owner.locked())
        self.prepare(other)

    def test_pending_preparation_and_refused_recognition_never_grant_new_foreground_owner(self):
        token, other = str(uuid4()), str(uuid4())
        self.fx.stall_readiness = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.prepare, token, status=400)
            try:
                self.assertTrue(self.fx.entered.wait(2))
                self.assertEqual(self.post("close", round=token)["state"], "draining")
                self.prepare(other, status=400)
                self.assertTrue(self.owner.locked())
            finally:
                self.fx.stall_readiness.set()
            pending.result(timeout=3)
        self.assertFalse(self.owner.locked())
        self.prepare(token, status=400)
        self.prepare(other)
        self.decode_fails = True
        error = self.cue(other, "codec", status=400)
        self.assertNotIn("private fixture diagnostic", error["error"])
        self.assertEqual(self.post("status", round=other)["state"], "refused")
        self.post("close", round=other)
        self.assertFalse(self.owner.locked())

    def test_interrupt_prevents_late_claim_exposure_and_only_new_generation_can_play(self):
        token = str(uuid4())
        self.prepare(token)
        draft = self.cue(token, "codec")
        generation = draft["generation"]
        self.post("render", round=token, generation=generation, text="One fixture cue.")
        self.state(token, "output_ready")
        self.fx.stall_readiness = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            claim = pool.submit(self.post, "claim", round=token, generation=generation, status=400)
            try:
                self.assertTrue(self.fx.entered.wait(2))
                self.assertEqual(self.post("interrupt", round=token, generation=generation)["state"], "draining")
                self.post("drained", round=token, generation=generation)
                self.cue(token, "codec", status=400)
                self.assertTrue(self.owner.locked())
            finally:
                self.fx.stall_readiness.set()
            self.assertNotIn("wav", claim.result(timeout=3))
        self.assertEqual(self.state(token, "ready")["played"], 0)
        fresh = self.offer(token, "codec")
        self.assertEqual(fresh["generation"], generation + 1)
        self.assertEqual(self.post("close", round=token)["state"], "draining")
        self.assertTrue(self.owner.locked())
        self.assertEqual(self.post("drained", round=token, generation=fresh["generation"])["state"], "closed")
        self.assertFalse(self.owner.locked())

    def test_close_during_synthetic_tts_never_allows_another_round_until_renderer_returns(self):
        token, other = str(uuid4()), str(uuid4())
        self.prepare(token)
        draft = self.cue(token, "codec")
        self.fx.stall_render = Event()
        try:
            self.post("render", round=token, generation=draft["generation"], text="One held synthesis.")
            self.assertTrue(self.fx.entered.wait(2))
            self.assertEqual(self.post("close", round=token)["state"], "draining")
            self.post("drained", round=token, generation=draft["generation"])
            self.prepare(other, status=400)
            self.assertTrue(self.owner.locked())
        finally:
            self.fx.stall_render.set()
        self.assertEqual(self.state(token, "closed")["played"], 0)
        self.assertFalse(self.owner.locked())
        self.prepare(other)

    def test_unverifiable_lease_release_never_advertises_an_idle_foreground_lane(self):
        token = str(uuid4())

        @contextmanager
        def failed_release():
            yield
            raise RuntimeError("private lease failure")

        self.api._admission = failed_release
        self.prepare(token)
        result = self.post("close", round=token, status=400)
        self.assertIn("ownership could not be verified", result["error"])
        self.assertNotIn("private lease failure", result["error"])
        self.assertTrue(self.api.busy())
        self.prepare(str(uuid4()), status=400)

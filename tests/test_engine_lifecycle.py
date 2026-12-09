"""Synthetic fixtures for exact, already-resident Ollama runner reuse."""
from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import Mock

from cast_desk.engine_lifecycle import resident_seconds
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.studio import Problem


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
        self.assertLess(second["idle_seconds"], first["idle_seconds"])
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

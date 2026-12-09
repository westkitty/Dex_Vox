"""Production App admission for the private manual spoken cue lane."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.server import App
from cast_desk.studio import Problem, Studio
from cast_desk.shelf import Shelf
from test_spoken_roundtable import FixtureTransport


class AppRoundtableAdmission(TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        studio = Studio(home.name)
        self.transport = FixtureTransport()
        studio.shelf = Shelf(studio, 21345, request=self.transport)
        for who in ("codec", "projector"):
            profile = "fixture-" + who
            studio.shelf.bind(who, profile, self.transport.profiles[profile]["fingerprint"], True)
        whisper = Path(home.name) / "configured-asr"
        whisper.mkdir()
        self.app = App(studio, model="fixture", whisper=whisper)
        self.addCleanup(self.app.close)
        self.backend = self.app.live.backend
        self.backend.ollama = lambda path, *_: (
            {"models": [{"name": "fixture:latest", "digest": "a" * 64}]}
            if path == "/api/tags" else {"capabilities": ["completion"]}
        )

        def forbidden(*_):
            self.fail("Setup must not request capture, generation or output.")

        self.backend.engines = LiveEnginePorts(forbidden, forbidden, forbidden)
        self.round = str(uuid4())
        self.prepare = {"round": self.round, "speakers": ["codec", "projector"],
                        "limit": 2, "acknowledged": True}

    def api(self, action, data):
        return self.app.routes("/api/spoken-roundtable/" + action, data)

    def test_round_serializes_native_foreground_and_cleans_occupancy(self):
        self.assertTrue(self.app.spoken_roundtable_available)
        self.assertEqual(self.api("prepare", self.prepare)["state"], "ready")
        self.assertFalse(self.transport.submitted)
        self.assertTrue(self.app.foreground_busy())
        self.assertGreater(self.app.routes("/api/release-occupancy", {})["open_sessions"], 0)
        with self.assertRaises(Problem):
            self.app.routes("/api/live/start", {"speaker": "codec", "text_only": True})
        with self.assertRaises(Problem):
            self.app.routes("/api/director/start", {})
        with self.assertRaises(Problem):
            self.app.routes("/api/transcribe", {})
        self.api("close", {"round": self.round})
        self.app.spoken_roundtable.reap()
        self.assertFalse(self.app.foreground_busy())
        self.assertTrue(all(v == 0 for v in self.app.routes("/api/release-occupancy", {}).values()))

    def test_synthetic_production_stand_ins_and_active_render_are_not_admitted(self):
        self.app.studio.test_voices = True
        self.assertFalse(self.app.spoken_roundtable_available)
        with self.assertRaises(Problem):
            self.api("prepare", self.prepare)
        self.app.studio.test_voices = False
        self.assertFalse(self.app.foreground_busy())
        self.assertTrue(self.app.render_admission.acquire(blocking=False))
        try:
            with self.assertRaises(Problem):
                self.api("prepare", {**self.prepare, "round": str(uuid4())})
        finally:
            self.app.render_admission.release()
        self.assertFalse(self.app.foreground_busy())

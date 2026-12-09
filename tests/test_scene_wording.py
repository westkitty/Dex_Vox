import hashlib
from http.server import ThreadingHTTPServer
import json
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cast_desk.server import App, Handler
from cast_desk.spoken_check import check_scene_review_step, plan_scene_review
from cast_desk.studio import Problem, RATE, Studio, canonical_wav


class SceneWordingTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.studio = Studio(home.name)
        self.sid = self.studio.add_scene("A fixture scene")["id"]

    def line(self, text, samples=None):
        line = self.studio.add_line(self.sid, "projector", text, 0)["lines"][-1]
        if samples is None:
            return line["id"], None
        raw = canonical_wav(b"\x13\x00" * samples)
        take = self.studio.import_take(line["id"], text, raw)
        return line["id"], take

    def revision(self):
        return self.studio.scene(self.sid)["edit_revision"]

    def plan(self):
        return plan_scene_review(self.studio, self.sid, self.revision())

    def step(self, plan, index, asr):
        return check_scene_review_step(self.studio, self.sid, plan["revision"], plan["plan_revision"], index, asr)

    def test_plan_has_no_transcripts_script_or_media_and_precise_skip_reasons(self):
        ready, present = self.line("There is actual wording.", RATE)
        no_take, _ = self.line("Not recorded.")
        no_words, _ = self.line("…", RATE)
        long, _ = self.line("Too long.", RATE * 20 + 1)
        short, _ = self.line("Too short.", RATE // 10 - 1)
        blocked, rejected = self.line("Never use a rejected voice.", RATE)
        with self.studio.connect() as db:
            db.execute("UPDATE take SET source='Unapproved fixture' WHERE id=?", (rejected,))
        before = self.studio.db.read_bytes()
        result = self.plan()
        self.assertEqual([r["line_id"] for r in result["lines"]], [ready, no_take, no_words, long, short, blocked])
        self.assertEqual([r["status"] for r in result["lines"]],
                         ["ready", "no_selection", "no_words", "outside_duration", "outside_duration", "not_playable"])
        self.assertEqual([r["index"] for r in result["lines"]], list(range(6)))
        self.assertEqual(result["lines"][0]["take_id"], present)
        self.assertFalse(any(text in json.dumps(result) for text in ("actual wording", "Not recorded", "rejected voice")))
        self.assertEqual(self.studio.db.read_bytes(), before)
        self.assertEqual(result, self.plan())

    def test_plan_skips_pause_only_lines_and_retains_spoken_negation(self):
        self.line("[Pause]", RATE)
        _, take = self.line("He has (pause) not been informed.", RATE)
        plan = self.plan()
        self.assertEqual([r["status"] for r in plan["lines"]], ["no_words", "ready"])
        asr = Mock(return_value="He has been informed.")
        delta = self.step(plan, 1, asr)
        asr.assert_called_once_with(self.studio.wav(take))
        self.assertEqual(delta["pause_markers"], 1)
        self.assertEqual(delta["counts"]["omission"], 1)
        self.assertEqual(delta["changes"][0]["script"], ["not"])

    def test_per_step_checks_only_exact_selected_bytes_and_never_writes(self):
        _, first = self.line("The first words.", RATE)
        target, preferred = self.line("The quiet route home now.", RATE * 2)
        plan = self.plan()
        before = self.studio.db.read_bytes()
        asr = Mock(return_value="The route home home now.")
        result = self.step(plan, 1, asr)
        asr.assert_called_once_with(self.studio.wav(preferred))
        self.assertNotEqual(asr.call_args.args[0], self.studio.wav(first))
        self.assertEqual(result["sha256"], hashlib.sha256(self.studio.wav(preferred)).hexdigest())
        self.assertEqual(result["plan_revision"], plan["plan_revision"])
        self.assertEqual((result["line_id"], result["index"]), (target, 1))
        self.assertEqual({r["kind"] for r in result["changes"]}, {"omission", "repeat"})
        self.assertIs(result["human_review"], True)
        self.assertEqual(self.studio.db.read_bytes(), before)

    def test_stale_other_line_and_malformed_indices_fail_before_recognition(self):
        later, _ = self.line("Other line.", RATE)
        self.line("Review this one.", RATE)
        old = self.plan()
        self.studio.import_take(later, "A new selected version.", canonical_wav(b"\x21\x00" * RATE))
        asr = Mock()
        with self.assertRaisesRegex(Problem, "Refresh"):
            self.step(old, 1, asr)
        plan = self.plan()
        for wrong in (-1, 24, True, "1"):
            with self.subTest(wrong=wrong), self.assertRaises(Problem):
                self.step(plan, wrong, asr)
        asr.assert_not_called()

    def test_other_checksum_change_during_recognition_never_yields_stale_report(self):
        _, other = self.line("Other line.", RATE)
        self.line("Review this one.", RATE)
        plan = self.plan()

        def recognize(_raw):
            with self.studio.connect() as db:
                db.execute("UPDATE take SET sha=? WHERE id=?", ("0" * 64, other))
            return "Review this one."

        with self.assertRaisesRegex(Problem, "Refresh"):
            self.step(plan, 1, recognize)

    def test_bad_sample_metadata_is_rejected_before_recognition(self):
        _, take = self.line("Planned duration.", RATE)
        with self.studio.connect() as db:
            db.execute("UPDATE take SET n=? WHERE id=?", (RATE * 2, take))
        plan = self.plan()
        asr = Mock()
        with self.assertRaisesRegex(Problem, "timing"):
            self.step(plan, 0, asr)
        asr.assert_not_called()

    def test_plan_can_preflight_without_asr_and_existing_voice_admission_blocks_steps(self):
        self.line("Ready.", RATE)
        route = "/api/scene/check-wording"
        app = App(self.studio)
        self.addCleanup(app.close)
        exact = {"scene_id": self.sid, "revision": self.revision()}
        plan = app.routes(route, exact)
        self.assertFalse(plan["available"])
        step = {**exact, "plan_revision": plan["plan_revision"], "index": 0}
        with patch("cast_desk.server.transcribe") as asr:
            with self.assertRaisesRegex(Problem, "existing local Whisper"):
                app.routes(route, step)
            app.whisper = "fixture-local"
            with app.live.pronunciation_slot():
                with self.assertRaisesRegex(Problem, "rehearsal is running"):
                    app.routes(route, step)
            asr.assert_not_called()

    def test_live_http_plan_and_step_are_loopback_and_explicit(self):
        self.line("First recorded fixture.", RATE)
        self.line("Second fixture.")
        app = App(self.studio, whisper="fixture-local")
        self.addCleanup(app.close)
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.app = app
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/scene/check-wording"

                def call(payload, header=True):
                    req = Request(url, json.dumps(payload).encode(), headers={
                        "Content-Type": "application/json", **({"X-Dex-Vox": "desk"} if header else {}),
                    })
                    with urlopen(req, timeout=3) as response:
                        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
                        return json.load(response)

                exact = {"scene_id": self.sid, "revision": self.revision()}
                with patch("cast_desk.server.transcribe", return_value="First recorded recorded fixture.") as asr:
                    plan = call(exact)
                    asr.assert_not_called()
                    self.assertTrue(plan["available"])
                    report = call({**exact, "plan_revision": plan["plan_revision"], "index": 0})
                    self.assertEqual(report["changes"][0]["kind"], "repeat")
                    self.assertEqual(asr.call_count, 1)
                    for payload, header, expected in (
                            ({**exact, "plan_revision": plan["plan_revision"], "index": 1}, True, 400),
                            ({**exact, "plan_revision": "0" * 64, "index": 0}, True, 400),
                            (exact, False, 403)):
                        with self.subTest(payload=payload), self.assertRaises(HTTPError) as denied:
                            call(payload, header)
                        self.assertEqual(denied.exception.code, expected)
                        denied.exception.close()
                    self.assertEqual(asr.call_count, 1)
            finally:
                server.shutdown()
                worker.join(3)

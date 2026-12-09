"""One selected character, exactly one reviewed cue and no implicit history."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend
from cast_desk.profiles import ProfileStore
from cast_desk.roundtable_reply import draft_reply
from cast_desk.studio import Problem, Studio


class RoundtableReplyTests(TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.profiles = ProfileStore(Path(home.name))
        self.profiles.update_settings("codec", {"prompt": "Red private persona."})
        self.profiles.update_settings("projector", {"prompt": "Blue private persona."})
        self.seen = []
        self.mutations = None
        self.output = ["Measure once. ", "Return later."]
        self.digest = "1" * 64

        def forbid(*_):
            self.fail("A text draft may not use the microphone or render/play a voice.")

        def stream(payload, stop):
            self.seen.append((payload, stop))
            yield from self.output
            if self.mutations:
                self.mutations()

        self.backend = LiveBackend(Studio(home.name), "fixture", None,
                                   engines=LiveEnginePorts(forbid, stream, forbid))
        self.backend.ollama = lambda route, *_: (
            {"models": [{"name": "fixture:latest", "digest": self.digest}]}
            if route == "/api/tags" else {"capabilities": ["completion"]}
        )

    def draft(self, who, cue, stop=None):
        return draft_reply(self.backend, self.profiles, who, cue, stop or Event())

    def test_two_characters_never_share_prompts_or_previous_cues(self):
        before = {p.name: p.read_bytes() for p in self.profiles.root.glob("*.json")}
        self.assertEqual(self.draft("codec", "First confidential fixture cue."), "Measure once. Return later.")
        self.assertEqual(self.draft("projector", "Second fixture cue."), "Measure once. Return later.")
        first, second = [request for request, _ in self.seen]
        for n, request in enumerate((first, second)):
            self.assertEqual([m["role"] for m in request["messages"]], ["system", "user"])
            self.assertEqual(request["model"], "fixture:latest")
            self.assertNotIn("tools", request)
            self.assertIn(("Red" if n == 0 else "Blue") + " private persona.", request["messages"][0]["content"])
            self.assertEqual(request["messages"][1]["content"], ("First confidential fixture cue." if n == 0 else "Second fixture cue."))
        self.assertNotIn("Blue private persona", str(first))
        self.assertNotIn("First confidential fixture cue", str(second))
        self.assertEqual({p.name: p.read_bytes() for p in self.profiles.root.glob("*.json")}, before)
        self.assertEqual(self.profiles.bookmarks("codec"), [])

    def test_invalid_output_or_digest_or_persona_drift_does_not_escape(self):
        for invalid in ([], ["   "], ["a" * 701], ["Control\x1b."], [123]):
            self.output = invalid
            with self.subTest(invalid=str(invalid)[:20]), self.assertRaises(Problem):
                self.draft("codec", "Cue.")
        self.output = ["Safe."]
        self.mutations = lambda: setattr(self, "digest", "2" * 64)
        with self.assertRaisesRegex(Problem, "could not be verified"):
            self.draft("codec", "Cue.")
        self.mutations = lambda: self.profiles.update_settings("codec", {"prompt": "Revised persona."})
        with self.assertRaisesRegex(Problem, "could not be verified"):
            self.draft("codec", "Cue.")

    def test_explicit_stop_and_deadline_do_not_publish_partial_reply(self):
        stop = Event()
        stop.set()
        with self.assertRaisesRegex(Problem, "stopped"):
            self.draft("codec", "Cue.", stop)
        self.assertEqual(self.seen, [])
        stop.clear()
        self.mutations = stop.set
        with self.assertRaisesRegex(Problem, "stopped"):
            self.draft("codec", "Cue.", stop)

        class Expire:
            def __init__(self, _seconds, expire):
                self.expire = expire

            def start(self):
                self.expire()

            def cancel(self):
                pass

        self.mutations = None
        with patch("cast_desk.roundtable_reply.Timer", Expire):
            with self.assertRaisesRegex(Problem, "timed out"):
                self.draft("projector", "Cue.")

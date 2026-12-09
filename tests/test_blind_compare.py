import tempfile
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch

from cast_desk.blind_compare import BlindComparison
from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.profiles import ProfileStore
from cast_desk.studio import Problem, Studio


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.studio = Studio(folder.name)
        self.profiles = ProfileStore(folder.name)
        self.refuse_audio = Mock(side_effect=AssertionError("Private comparison reached an audio engine."))
        self.stream = Mock(side_effect=lambda data, stop: iter(("Private fixture reply.",)))
        backend = LiveBackend(self.studio, "fixture", None,
                              engines=LiveEnginePorts(self.refuse_audio, self.stream, self.refuse_audio))
        self.digest = "1" * 64
        backend.ollama = lambda path,*_: (
            {"models":[{"name":"fixture:latest","digest":self.digest}]} if path == "/api/tags"
            else {"capabilities":["completion"]})
        self.live = LiveDesk(backend, self.profiles, synthetic=True)
        self.comparison = BlindComparison(self.live)
        self.addCleanup(self.live.shutdown)
        self.addCleanup(self.comparison.shutdown)

    def start(self, cue="Same comparison cue."):
        return self.comparison.routes("start", {"speakers":["mabel","codec"],"cue":cue})

    def go(self, row, action, **extra):
        return self.comparison.routes(action, {"pair":row["pair"], **extra})

    def settle(self, row):
        end = monotonic() + 3
        while monotonic() < end:
            state = self.go(row, "poll")
            if not state["busy"]:
                return state
            sleep(.01)
        self.fail("Pair did not settle.")

    def test_real_live_isolation_same_options_and_explicit_reveal(self):
        self.profiles.update_settings("mabel", {"prompt":"First fixture persona.", "response_policy":"brief"})
        self.profiles.update_settings("codec", {"prompt":"Other fixture persona.", "response_policy":"deliberate"})
        self.profiles.save_recap("codec", "Unrelated private note", "This recap must never enter a comparison.")
        before = self.studio.db.read_bytes()
        with patch("cast_desk.blind_compare.randbelow", return_value=0):
            result = self.settle(self.start())
        self.assertEqual(result["state"], "ready", result)
        self.assertTrue(result["no_history"] and result["text_only"])
        self.assertEqual(set(result["replies"][0]), {"label","text"})
        self.assertEqual(set(result["replies"][1]), {"label","text"})
        a,b = (c.args[0] for c in self.stream.call_args_list)
        self.assertEqual(a["model"], b["model"])
        self.assertEqual(a["options"], b["options"])
        for args, persona in ((a,"Other fixture persona."),(b,"First fixture persona.")):
            self.assertEqual(args["messages"], [
                {"role":"system","content":persona+" This is a text chat. Reply directly and concisely."},
                {"role":"user","content":"Same comparison cue."}])
        self.assertEqual(before, self.studio.db.read_bytes())
        named = self.go(result, "choose", choice="B")
        self.assertEqual(named["choice"], "B")
        self.assertEqual([p["character"] for p in named["replies"]], ["Codec","Mabel"])
        self.assertTrue(all(p["revision"] for p in named["replies"]))
        with self.assertRaises(Problem):
            self.go(result, "choose", choice="A")
        self.assertEqual(self.go(result, "cancel")["replies"], [])
        self.refuse_audio.assert_not_called()

    def test_profile_changed_and_restored_rejects_entire_pair(self):
        def respond(*_):
            self.profiles.update_settings("codec", {"prompt":"Changed during generation."})
            self.profiles.update_settings("codec", {"prompt":""})
            yield "No result should survive."
        self.stream.side_effect = respond
        result = self.settle(self.start())
        self.assertEqual(result["state"], "failed", result)
        self.assertIn("changed", result["error"])
        self.assertEqual(result["replies"], [])
        self.stream.assert_called_once()

    def test_model_change_rejects_entire_pair(self):
        def respond(*_):
            self.digest = "2" * 64
            yield "No result should survive."
        self.stream.side_effect = respond
        result = self.settle(self.start())
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(result["replies"], [])
        self.stream.assert_called_once()

    def test_stopped_reply_does_not_restart_or_reappear(self):
        entered = Event()
        drained = Event()
        def respond(data, stop):
            entered.set()
            stop.wait(2)
            drained.wait(2)
            yield "Late result must not appear."
        self.stream.side_effect = respond
        result = self.start()
        self.assertTrue(entered.wait(1))
        self.assertEqual(self.go(result, "cancel")["state"], "cancelled")
        with self.assertRaises(Problem):
            self.start()
        with self.assertRaises(Problem):
            self.go(result, "choose", choice="A")
        drained.set()
        result = self.settle(result)
        self.assertEqual(result["replies"], [])
        self.assertFalse(any(self.live.release_occupancy().values()))
        self.stream.assert_called_once()

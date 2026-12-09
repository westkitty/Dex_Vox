"""Local-only reply budgets exercise selected transport using fixture engines."""

import unittest
from unittest.mock import Mock

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveDesk
from cast_desk.studio import Problem


class LocalInferencePresets(unittest.TestCase):
    def setUp(self):
        self.studio = Mock()
        self.recognize = Mock(side_effect=AssertionError("Text used a microphone."))
        self.render = Mock(side_effect=AssertionError("Text synthesized a voice."))
        self.stream = Mock(side_effect=lambda _payload, _stop: iter(("Fixture reply.",)))
        self.backend = LiveBackend(self.studio, "local-chat", "/fixture",
                                  engines=LiveEnginePorts(self.recognize, self.stream, self.render))
        self.model_info = {"capabilities": ["completion"]}
        self.backend.ollama = Mock(side_effect=self.model_api)
        self.desk = LiveDesk(self.backend, synthetic=True)
        self.addCleanup(self.desk.shutdown)

    def model_api(self, path, data=None, timeout=4):
        if path == "/api/tags":
            return {"models": [{"name": name,"digest":str(i)*64} for i,name in enumerate(("local-chat:latest", "embed:latest", "remote:latest"),1)]}
        if path == "/api/show":
            if data["model"] == "embed:latest":
                return {"capabilities": ["embedding"]}
            if data["model"] == "remote:latest":
                return {"capabilities": ["completion"], "remote_model": "product", "remote_host": "fixture"}
            return self.model_info
        if path == "/api/generate":
            return {}
        if path == "/api/ps":
            return {"models": [{"name": "local-chat:latest"}]}
        self.fail("Unexpected model operation " + path)

    def test_effective_preset_reaches_chat_without_changing_model_voice_or_privacy(self):
        for preset, count in (("standard", 100), ("quick", 56), ("extended", 160)):
            started = self.desk.start("codec", text_only=True, no_history=True, inference_preset=preset)
            self.addCleanup(self.desk.close, started["session"])
            session = self.desk.get(started["session"])
            self.assertEqual(started["model"], "local-chat:latest")
            self.assertTrue(started["no_history"])
            self.assertEqual(started["inference_preset"], preset)
            options = {"num_predict": count, "num_ctx": 2048}
            self.assertEqual(started["inference_options"], options)
            session.submit_text("Fixture words.")
            session.future.result(2)
            payload, _stop = self.stream.call_args.args
            self.assertEqual(payload["model"], "local-chat:latest")
            self.assertEqual(payload["options"], options)
            self.assertEqual(session.diagnostics()["inference_options"], options)
            self.assertEqual(session.diagnostics()["inference_preset"], preset)
            self.assertFalse(session.heard)
        self.recognize.assert_not_called()
        self.render.assert_not_called()

    def test_invalid_nonlocal_and_unconfirmed_models_fail_before_warm_or_chat(self):
        for choice, model, error in (
            ("other", "local-chat", "preset"),
            (None, "local-chat", "preset"),
            (["quick"], "local-chat", "preset"),
            ("quick", "missing", "not installed"),
            ("quick", "embed", "conversation support"),
            ("extended", "remote", "local"),
        ):
            with self.assertRaisesRegex(Problem, error):
                self.desk.prepare_model(model, inference_preset=choice)
            with self.assertRaisesRegex(Problem, error):
                self.desk.start("codec", model=model, text_only=True, inference_preset=choice)
        self.model_info = {"details": {"family": "fixture"}}
        with self.assertRaisesRegex(Problem, "conversation support"):
            self.desk.prepare_model(inference_preset="extended")
        self.assertFalse(any(c.args[0] == "/api/generate" for c in self.backend.ollama.call_args_list))
        self.assertEqual(self.desk.release_occupancy()["model_preparations"], 0)
        self.stream.assert_not_called()

    def test_warm_context_matches_generation_and_standard_uses_local_admission(self):
        warm = self.desk.prepare_model(inference_preset="quick")
        self.assertEqual(warm["loaded"], "local-chat:latest")
        self.assertEqual(warm["inference_options"], {"num_predict": 56, "num_ctx": 2048})
        self.backend.ollama.assert_any_call("/api/generate", {
            "model": "local-chat:latest", "keep_alive": "90s", "stream": False, "options": {"num_ctx": 2048},
        }, timeout=75)
        self.backend.ollama.reset_mock()
        start = self.desk.start("codec", text_only=True)
        self.assertEqual(start["inference_preset"], "standard")
        self.assertEqual([c.args[0] for c in self.backend.ollama.call_args_list], ["/api/tags","/api/show","/api/tags"])

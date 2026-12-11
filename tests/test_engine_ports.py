import sys
import time
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import MagicMock, Mock, patch

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.live import LiveBackend, LiveSession
from cast_desk.studio import Problem, canonical_wav


PCM = b"\x21\x00" * 6400
WAV = canonical_wav(b"\x11\x00" * 2400)
BINDING = {"profile": "fixture-profile", "fingerprint": "test-fingerprint", "engine": "exact"}


class EnginePortsTest(unittest.TestCase):
    def setUp(self):
        self.studio = Mock()
        self.studio.voice_binding.return_value = BINDING.copy()
        self.studio.shelf.validate_binding.return_value = {"name": "Fixture Voice", "approval": "approved"}
        self.studio.shelf.render.return_value = WAV
        self.recognize = Mock(return_value="Synthetic fixture words.")
        self.stream = Mock(side_effect=lambda payload, stop: iter(("One ", "fixture reply.")))
        self.render = Mock(return_value=WAV)
        self.ports = LiveEnginePorts(self.recognize, self.stream, self.render)
        self.backend = LiveBackend(self.studio, "model:default", Path("/fixture/whisper"), engines=self.ports)

    def test_hardware_free_real_session_calls_three_ports_with_existing_policies(self):
        session = LiveSession("codec", self.backend, model="model:exact", warm=True, synthetic=True,
                              pinned_voice=self.backend.preflight("codec"))
        self.addCleanup(session.close)
        turn = session.submit(PCM)["turn"]
        cursor = 0
        frames = []
        limit = time.monotonic() + 2
        while time.monotonic() < limit:
            result = session.poll(cursor, .05)
            cursor = result["cursor"]
            frames.extend(result["events"])
            if any(row["type"] == "drained" for row in frames):
                break
        drained = next(row for row in frames if row["type"] == "drained")
        self.assertEqual(drained["samples"], 2400)
        self.assertTrue(session.ack(turn, 2400)["heard"])
        self.recognize.assert_called_once_with(PCM, Path("/fixture/whisper"))
        payload, stop = self.stream.call_args.args
        self.assertEqual(payload, {
            "model": "model:exact", "messages": [payload["messages"][0],
                {"role": "user", "content": "Synthetic fixture words."}],
            "stream": True, "keep_alive": "90s", "options": {"num_predict": 100, "num_ctx": 2048},
        })
        self.render.assert_called_once_with("codec", "One fixture reply.", BINDING, stop)
        self.assertEqual(list(session.heard), [("Synthetic fixture words.", "One fixture reply.")])
        self.studio.renderer.assert_not_called()
        self.studio.shelf.render.assert_not_called()

    def test_first_speech_diagnostics_only_record_known_phases_for_current_turn(self):
        entered = Event()
        release = Event()
        phase_counts = []
        def observed(speaker, spoken, pinned, stop, on_phase):
            phase_counts.append(speaker)
            on_phase("loading-model")
            on_phase("PRIVATE UNKNOWN")
            entered.set()
            self.assertTrue(release.wait(2))
            on_phase("generating")
            return WAV
        self.backend.engines = LiveEnginePorts(self.recognize, self.stream, self.render,
                                               render_observed=observed)
        session = LiveSession("codec", self.backend, synthetic=True, pinned_voice=BINDING)
        self.addCleanup(session.close)
        self.addCleanup(release.set)
        session.submit_text("Typed turn.")
        self.assertTrue(entered.wait(2))
        row, = session.diagnostics()["timings"]
        self.assertIsInstance(row["first_voice_loading_observed_ms"], int)
        self.assertNotIn("first_voice_generating_observed_ms",row)
        self.assertNotIn("PRIVATE", repr(row))
        session.interrupt()
        release.set()
        session.future.result(timeout=2)
        row = session.diagnostics()["timings"][0]
        self.assertNotIn("first_voice_generating_observed_ms",row)
        self.assertEqual(phase_counts,["codec"])
        self.render.assert_not_called()
        self.assertFalse(any(event["type"]=="audio" for event in session.poll(0,0)["events"]))

    def test_stopped_and_stale_bindings_do_not_reach_injected_engines(self):
        stop = Event()
        stop.set()
        self.assertEqual(self.backend.hear(PCM, stop), "")
        self.assertEqual(list(self.backend.generate([], stop)), [])
        self.assertEqual(self.backend.say("codec", "Line.", stop, pinned=BINDING), b"")
        self.recognize.assert_not_called()
        self.stream.assert_not_called()
        self.render.assert_not_called()
        self.studio.voice_binding.return_value = {**BINDING, "fingerprint": "changed"}
        with self.assertRaisesRegex(Problem, "voice changed"):
            self.backend.say("codec", "Line.", Event(), pinned=BINDING)
        self.render.assert_not_called()
        self.studio.renderer.assert_not_called()

    def test_asr_rechecks_stop_after_waiting_for_existing_lock(self):
        stop, entered = Event(), Event()
        replies = []

        def read():
            entered.set()
            replies.append(self.backend.hear(PCM, stop))

        with self.backend.asr_lock:
            worker = Thread(target=read)
            worker.start()
            self.assertTrue(entered.wait(1))
            stop.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(replies, [""])
        self.recognize.assert_not_called()

    def test_default_local_adapter_preserves_mlx_ollama_and_exact_shelf_calls(self):
        fake_numpy, fake_whisper, ollama = Mock(), Mock(), Mock(return_value=iter(("Result",)))
        samples, float_samples, normalized = Mock(), MagicMock(), object()
        fake_numpy.frombuffer.return_value = samples
        samples.astype.return_value = float_samples
        float_samples.__truediv__.return_value = normalized
        fake_whisper.transcribe.return_value = {"text": " Transcript. "}
        with patch.dict(sys.modules, {"numpy": fake_numpy, "mlx_whisper": fake_whisper}),                 patch("cast_desk.engine_ports.stream_chat", ollama):
            backend = LiveBackend(self.studio, "default", "/only/local")
            stop = Event()
            self.assertEqual(backend.hear(PCM, stop), "Transcript.")
            self.assertEqual(list(backend.generate([], stop)), ["Result"])
            self.assertEqual(backend.say("codec", "A line.", stop, pinned=BINDING), WAV)
        fake_numpy.frombuffer.assert_called_once_with(PCM, dtype="<i2")
        samples.astype.assert_called_once_with("float32")
        float_samples.__truediv__.assert_called_once_with(32768)
        fake_whisper.transcribe.assert_called_once_with(normalized, path_or_hf_repo="/only/local", language="en",
                                                       condition_on_previous_text=False, verbose=None)
        ollama.assert_called_once_with({"model": "default", "messages": [], "stream": True,
                                      "options": {"num_predict": 100, "num_ctx": 2048}}, stop)
        self.studio.shelf.render.assert_called_once_with("codec", "A line.", BINDING, stop=stop)
        self.studio.renderer.assert_not_called()

    def test_unbound_path_still_requires_studio_permissions_and_only_uses_fixture_renderer(self):
        self.studio.voice_binding.side_effect = Problem("Enable Voice Shelf first.")
        with self.assertRaisesRegex(Problem, "Enable Voice Shelf"):
            self.backend.say("codec", "Line.", Event())
        self.studio.renderer.assert_not_called()
        self.render.assert_not_called()

        self.studio.voice_binding.side_effect = None
        self.studio.voice_binding.return_value = None
        self.studio.renderer.return_value = WAV
        self.assertEqual(self.backend.say("codec", "Fixture only.", Event()), WAV)
        self.studio.renderer.assert_called_once_with("codec", "Fixture only.")
        self.render.assert_not_called()

    def test_asr_default_error_remains_nonrevealing_and_does_not_fallback(self):
        self.recognize.side_effect = RuntimeError("Private model fixture path")
        with self.assertRaisesRegex(Problem, "^The local MLX Whisper model could not transcribe the turn[.]$"):
            self.backend.hear(PCM, Event())
        self.stream.assert_not_called()
        self.render.assert_not_called()

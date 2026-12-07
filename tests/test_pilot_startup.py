import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from pilot_startup import warm_whisper


class PilotStartupTests(unittest.TestCase):
    def test_warms_installed_model_from_memory_without_a_recording(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory)
            (model / "config.json").write_text("{}")
            (model / "weights.npz").write_bytes(b"fixture-not-model-weights")
            transcribe = Mock(return_value={"text": ""})
            self.assertIsNone(warm_whisper(model, transcribe=transcribe))

            transcribe.assert_called_once()
            (audio,), options = transcribe.call_args
            self.assertEqual(audio.shape, (16_000,))
            self.assertEqual(audio.dtype.name, "float32")
            self.assertFalse(audio.any())
            self.assertEqual(options, {
                "path_or_hf_repo": str(model.resolve()),
                "language": "en",
                "condition_on_previous_text": False,
                "verbose": None,
            })
            self.assertEqual({asset.name for asset in model.iterdir()}, {"config.json", "weights.npz"})

    def test_incomplete_local_model_fails_before_loading_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory)
            (model / "config.json").write_text("{}")
            transcribe = Mock()
            for empty in (False, True):
                with self.subTest(empty=empty):
                    if empty:
                        (model / "weights.npz").touch()
                    with self.assertRaisesRegex(RuntimeError, "Missing or empty local Whisper asset: .*weights.npz"):
                        warm_whisper(model, transcribe=transcribe)
            transcribe.assert_not_called()

    def test_engine_failure_is_not_a_ready_result_or_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory)
            (model / "config.json").write_text("{}")
            (model / "weights.npz").write_bytes(b"fixture-not-model-weights")
            transcribe = Mock(side_effect=ValueError("invalid fixture"))
            with self.assertRaisesRegex(RuntimeError, "failed its offline startup check") as result:
                warm_whisper(model, transcribe=transcribe)
            self.assertIsInstance(result.exception.__cause__, ValueError)
            transcribe.assert_called_once()

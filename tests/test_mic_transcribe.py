"""Push-to-talk transcription: input bounds, subprocess contract, error mapping.

The real path shells out to ffmpeg for decoding and to a Python subprocess
for MLX Whisper; both are mocked here so the safety bounds and the user-facing
failure messages are covered without a microphone, model weights or ffmpeg.
"""
import subprocess
import sys
import unittest
from unittest.mock import patch

from cast_desk.mic import transcribe
from cast_desk.studio import Problem

MODEL = "/models/fake-whisper"
DECODED_OK = b"\x01\x00" * 16_000  # 1 s of 16 kHz mono signed 16-bit PCM


def completed(stdout):
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr=b"")


class MicTranscribeTest(unittest.TestCase):
    def test_requires_model_configuration(self):
        with self.assertRaisesRegex(Problem, "Push-to-talk is not configured"):
            transcribe(b"\x00" * 8000, None)

    def test_rejects_empty_and_oversized_audio(self):
        with self.assertRaisesRegex(Problem, "short utterance"):
            transcribe(b"", MODEL)
        with self.assertRaisesRegex(Problem, "short utterance"):
            transcribe(b"\x00" * 2_000_001, MODEL)

    @patch("cast_desk.mic.subprocess.run")
    def test_happy_path_decodes_then_runs_the_pinned_python_subprocess(self, run):
        run.side_effect = [completed(DECODED_OK), completed(b" The page was filed.\n")]
        text = transcribe(b"\x00" * 90_000, MODEL)
        self.assertEqual(text, "The page was filed.")
        self.assertEqual(run.call_count, 2)
        decode_argv = run.call_args_list[0].args[0]
        self.assertEqual(decode_argv[0], "ffmpeg")
        self.assertIn("-t", decode_argv)
        self.assertIn("pipe:0", decode_argv)
        self.assertEqual(run.call_args_list[0].kwargs["input"], b"\x00" * 90_000)
        self.assertEqual(run.call_args_list[0].kwargs["timeout"], 12)
        whisper_argv = run.call_args_list[1].args[0]
        self.assertEqual(whisper_argv[0], sys.executable)
        self.assertEqual(whisper_argv[1], "-c")
        self.assertIn("mlx_whisper", whisper_argv[2])
        self.assertIn(MODEL, whisper_argv)
        self.assertEqual(run.call_args_list[1].kwargs["timeout"], 45)
        # The decode runs with no shell: argv list only.
        self.assertNotIn("shell", run.call_args_list[0].kwargs)
        self.assertNotIn("shell", run.call_args_list[1].kwargs)

    @patch("cast_desk.mic.subprocess.run")
    def test_decoder_failure_maps_to_the_typable_fallback_message(self, run):
        run.side_effect = subprocess.CalledProcessError(1, "ffmpeg")
        with self.assertRaisesRegex(Problem, "You can still type the turn"):
            transcribe(b"\x00" * 90_000, MODEL)

    @patch("cast_desk.mic.subprocess.run")
    def test_decoder_timeout_maps_to_the_typable_fallback_message(self, run):
        run.side_effect = subprocess.TimeoutExpired("ffmpeg", 12)
        with self.assertRaisesRegex(Problem, "You can still type the turn"):
            transcribe(b"\x00" * 90_000, MODEL)

    @patch("cast_desk.mic.subprocess.run")
    def test_short_decoded_audio_is_rejected_before_recognition(self, run):
        run.return_value = completed(b"\x01\x00" * 100)  # 200 bytes < 3200
        with self.assertRaisesRegex(Problem, "No usable microphone audio"):
            transcribe(b"\x00" * 90_000, MODEL)
        self.assertEqual(run.call_count, 1)

    @patch("cast_desk.mic.subprocess.run")
    def test_odd_decoded_byte_length_is_rejected_before_recognition(self, run):
        run.return_value = completed(b"\x01" * 3201)
        with self.assertRaisesRegex(Problem, "No usable microphone audio"):
            transcribe(b"\x00" * 90_000, MODEL)
        self.assertEqual(run.call_count, 1)

    @patch("cast_desk.mic.subprocess.run")
    def test_empty_recognizer_output_maps_to_the_fallback_message(self, run):
        run.side_effect = [completed(DECODED_OK), completed(b"")]
        with self.assertRaisesRegex(Problem, "You can still type the turn"):
            transcribe(b"\x00" * 90_000, MODEL)

    @patch("cast_desk.mic.subprocess.run")
    def test_overlong_transcript_is_rejected_by_the_dialogue_limit(self, run):
        run.side_effect = [completed(DECODED_OK), completed(b"x" * 800)]
        with self.assertRaisesRegex(Problem, "1.700 characters"):
            transcribe(b"\x00" * 90_000, MODEL)

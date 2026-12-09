"""Pure input/scoring checks and a synthetic isolated worker; never load MLX."""
import errno
import hashlib
import io
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch
import wave

from scripts import mlx_hardware_acceptance as lab


def pcm_wav(*, rate=16000, seconds=4, sample=b"\x01\x02"):
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", ""))
        writer.writeframes(sample * rate * seconds)
    return output.getvalue()


class HardwareLabBoundaries(unittest.TestCase):
    def test_matching_audio_across_full_final_and_bounded_prefixes(self):
        pcm = lab.read_pcm(pcm_wav())
        observed = []

        def recognize(data):
            observed.append(data)
            return lab.FIXTURE

        clock = iter(value / 1000 for value in range(12))
        report = list(lab.compare_fixture(pcm, recognize, clock=lambda: next(clock)))
        self.assertEqual([row["operation"] for row in report],
                         ["cold_full", "warm_full", "prefix_0", "prefix_1", "prefix_2", "final"])
        self.assertEqual([row["audio_ms"] for row in report], [4000, 4000, 1500, 2500, 3500, 4000])
        self.assertEqual(observed[:2] + observed[-1:], [pcm] * 3)
        self.assertEqual(observed[2:5], [pcm[:n * 2] for n in (24000, 40000, 56000)])
        self.assertTrue(all(row["decode_ms"] == 1 for row in report))
        self.assertEqual(report[-1]["errors"], 0)
        self.assertNotIn(lab.FIXTURE, str(report))
        self.assertEqual(lab.score_words("The blue folder.", "a blue folder"), {
            "errors": 1, "reference_words": 3, "output_words": 3,
        })

    def test_spanish_is_separate_and_only_bounded_metrics_are_exported(self):
        pcm = lab.read_pcm(pcm_wav())
        spanish = lab.FIXTURES["es"]
        shots = list(lab.compare_fixture(pcm, lambda _: spanish, language="es"))
        self.assertEqual(shots[-1]["errors"], 0)
        self.assertEqual(shots[-1]["reference_words"], 15)
        self.assertNotIn(spanish, str(shots))
        self.assertGreater(list(lab.compare_fixture(pcm, lambda _: lab.FIXTURE,
                                                   language="es"))[-1]["errors"], 0)
        with self.assertRaisesRegex(lab.LabError, "pinned English or Spanish"):
            list(lab.compare_fixture(pcm, self.fail, language="auto"))
        for language in ("en", "es"):
            value = subprocess.check_output(
                [sys.executable, "-I", "-B", "scripts/mlx_hardware_acceptance.py",
                 "--fixture-language", language, "--fixture-text"], text=True).strip()
            self.assertEqual(value, lab.FIXTURES[language])

    def test_spanish_hash_cannot_select_arbitrary_audio(self):
        from types import SimpleNamespace
        with patch.object(lab, "_require_seatbelt"), patch.object(lab, "authorize_model_shape") as model:
            args = SimpleNamespace(fixture_language="es", wav_sha256="0" * 64)
            with self.assertRaisesRegex(lab.LabError, "exact published fixture"):
                lab.run_lab(args)
            model.assert_not_called()

    def test_bad_wavs_fail_by_format_time_or_silence(self):
        for raw in (b"not a wave", pcm_wav(rate=24000), pcm_wav(seconds=1), pcm_wav(sample=b"\0\0")):
            with self.subTest(size=len(raw)), self.assertRaises(lab.LabError):
                lab.read_pcm(raw)

    def test_sha_file_identity_identity_change_and_no_model_path_fallback(self):
        with TemporaryDirectory() as name:
            root = Path(name).resolve()
            path = root / "weights.npz"
            data = b"opaque fixture data"
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            self.assertEqual(lab.authorize_model_shape(root), root)
            identity = lab._scan(path, digest, 100)
            with self.assertRaises(lab.LabError):
                lab._scan(path, "0" * 64, 100)
            path.write_bytes(data + b"changed")
            with self.assertRaises(lab.LabError):
                lab._check(path, identity)
            path.unlink()
            path.symlink_to(root / "anything")
            with self.assertRaises((OSError, lab.LabError)):
                lab._scan(path, digest, 100)
            with self.assertRaises(lab.LabError):
                lab.authorize_model_shape("owner/model")
            (root / "weights.safetensors").touch()
            with self.assertRaises(lab.LabError):
                lab.authorize_model_shape(root)

    def test_unsupported_host_never_reads_paths_or_spawns(self):
        class Untouchable:
            @property
            def model_dir(self):
                raise AssertionError("Should not inspect inputs")
        with patch.object(lab.platform, "system", return_value="Linux"), \
             patch.object(lab.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(lab.LabError, "Apple Silicon"):
                lab.run_lab(Untouchable())
            popen.assert_not_called()

    def test_offline_sandbox_attestation_requires_permission_denial_not_connection_failure(self):
        with patch.object(lab.socket, "socket") as sock:
            sock.return_value.connect_ex.return_value = errno.ECONNREFUSED
            with self.assertRaisesRegex(lab.LabError, "deny-network"):
                lab._network_denied()
            sock.return_value.connect_ex.return_value = errno.EPERM
            lab._network_denied()
            sock.return_value.connect_ex.assert_called_with(("127.0.0.1", 9))

    def test_hardware_worker_supervisor_quarantines_a_real_synthetic_process(self):
        source = (
            "import signal,sys,threading;"
            "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
            "sys.stdin.buffer.read();"
            "print('{\"stage\":\"native_call\"}',flush=True);threading.Event().wait()"
        )
        with TemporaryDirectory() as home, lab._Worker(
                [sys.executable, "-I", "-S", "-c", source], b"{}", home) as worker:
            self.assertEqual(worker.event(monotonic() + 2), {"stage": "native_call"})
            result = worker.cancel()
            self.assertEqual(result["return_code"], -signal.SIGKILL)
            self.assertTrue(result["leader_reaped"] and result["group_pipe_eof"])
            self.assertIsNone(worker.event(monotonic() + 2))
        safe = subprocess.check_output(
            [sys.executable, "-I", "-B", "scripts/mlx_hardware_acceptance.py", "--fixture-text"], text=True)
        self.assertEqual(safe.strip(), lab.FIXTURE)

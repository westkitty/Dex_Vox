#!/usr/bin/env python3
"""Optional single-fixture MLX Whisper acceptance lab; not called by Dex Vox.

Run with the existing MLX environment on Apple Silicon. Read the public neutral
fixture from a pinned WAV. No models or dependencies are installed; non-Mac,
missing seatbelt, changing file identity and ineffective offline enforcement
fail closed. Stdout is redacted metrics only. No public listener or live mic.
"""

from collections import deque
from contextlib import closing
import argparse
import errno
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import socket
import stat
import subprocess
import sys
import tempfile
from time import monotonic, perf_counter
import unicodedata
import wave

if __package__:
    from .asr_process_probe import ProbeError, SyntheticASRProbe, _unique_fields
else:
    # -I excludes cwd and the script directory; add only this trusted source folder.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from asr_process_probe import ProbeError, SyntheticASRProbe, _unique_fields


FIXTURE = "A blue folder is beside the window. Please close the side door after the rain stops."
FIXTURES = {
    "en": FIXTURE,
    "es": "Esto parece tener sentido, ya que en la Tierra no se percibe su movimiento, ¿cierto?",
}
# Google FLEURS es_419 test utterance 7285658688146080595; CC BY 4.0.
# Exact repackaged PCM from podscripter-project/test-fixtures, 6e1c1ec; see docs.
FIXTURE_AUDIO_SHA256 = {"es": "9dc159a02ad706936a0af3a69f78a5afb37686e27e8e05ceecdabcd8e31185e2"}
PINNED_MLX_WHISPER = "0.4.3"
SEATBELT = Path("/usr/bin/sandbox-exec")
OFFLINE_PROFILE = "(version 1) (allow default) (deny network*)"
SCRIPT = str(Path(__file__).resolve())
MIN_FRAMES = 4 * 16_000
MAX_FRAMES = 12 * 16_000
MAX_WAV_BYTES = 2 * MAX_FRAMES + 4096
MAX_MODEL_BYTES = 8 * (1024 ** 3)
TIME_BUDGET = 120.0
_PREFIX_FRAMES = (24_000, 40_000, 56_000)
_OPERATIONS = ("cold_full", "warm_full", "prefix_0", "prefix_1", "prefix_2", "final")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class LabError(ValueError):
    pass


def _identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise LabError("Probe input must be a regular pinned file.")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _absolute(path):
    p = Path(path)
    if not p.is_absolute() or p != p.resolve(strict=True):
        raise LabError("Supply an existing absolute canonical local path, not a link or model repository ID.")
    return p


def _scan(path, sha, cap):
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise LabError("Each input requires its exact lowercase SHA-256.")
    p = _absolute(path)
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as reader:
        identity = _identity(os.fstat(reader.fileno()))
        if not 0 < identity[2] <= cap:
            raise LabError("Probe input exceeds its bound.")
        digest = hashlib.sha256()
        remaining = identity[2]
        while remaining:
            block = reader.read(min(remaining, 1024 * 1024))
            if not block:
                raise LabError("Pinned input was truncated while being measured.")
            digest.update(block)
            remaining -= len(block)
        if _identity(os.fstat(reader.fileno())) != identity or digest.hexdigest() != sha:
            raise LabError("Pinned input did not match SHA-256 or changed during validation.")
    if _identity(p.lstat()) != identity:
        raise LabError("Pinned input was replaced during validation.")
    return identity


def _check(p, expected):
    if _identity(p.lstat()) != tuple(expected):
        raise LabError("Pinned input identity changed.")


def authorize_model_shape(model_dir):
    root = _absolute(model_dir)
    if not root.is_dir() or os.path.lexists(root / "weights.safetensors"):
        raise LabError("Choose an unambiguous local MLX model directory containing weights.npz.")
    return root


def _require_seatbelt():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise LabError("Apple Silicon and an effective macOS deny-network sandbox are required.")
    status = SEATBELT.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_uid != 0 or status.st_mode & 0o022:
        raise LabError("The system sandbox executable could not be verified.")


def _network_denied():
    # An absent loopback listener yields ECONNREFUSED when unsandboxed, not
    # EPERM/EACCES. This makes no external connection or DNS lookup.
    try:
        with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as check:
            check.settimeout(.25)
            result = check.connect_ex(("127.0.0.1", 9))
    except PermissionError as exc:
        result = exc.errno
    if result not in (errno.EACCES, errno.EPERM):
        raise LabError("The child could not establish deny-network enforcement.")


def read_pcm(raw):
    try:
        with wave.open(io.BytesIO(raw), "rb") as file:
            n = file.getnframes()
            if (file.getnchannels(), file.getsampwidth(), file.getframerate(), file.getcomptype()) != (1, 2, 16000, "NONE"):
                raise LabError("Use uncompressed 16 kHz mono signed 16-bit WAV.")
            if not MIN_FRAMES <= n <= MAX_FRAMES:
                raise LabError("The neutral fixture must be 4 to 12 seconds long.")
            pcm = file.readframes(n)
            if len(pcm) != n * 2 or not any(pcm):
                raise LabError("Fixture audio is silent or truncated.")
            return pcm
    except (EOFError, wave.Error) as exc:
        raise LabError("The fixture is not a complete PCM WAV.") from exc


def _tokens(text):
    if not isinstance(text, str) or len(text) > 700:
        raise LabError("Transcription exceeded the lab output bound.")
    return re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold())


def score_words(reference, hypothesis):
    ref, hyp = _tokens(reference), _tokens(hypothesis)
    prev = list(range(len(hyp) + 1))
    for i, expected in enumerate(ref, 1):
        row = [i]
        for j, got in enumerate(hyp, 1):
            row.append(min(row[-1] + 1, prev[j] + 1, prev[j - 1] + (got != expected)))
        prev = row
    return {"errors": prev[-1], "reference_words": len(ref), "output_words": len(hyp)}


def compare_fixture(pcm, transcribe, clock=perf_counter, *, language="en"):
    """Run full-frame baseline, bounded prefix samples, and the exact final frame."""
    if type(language) is not str or language not in FIXTURES:
        raise LabError("Use the pinned English or Spanish speech fixture.")
    reference = FIXTURES[language]
    shots = [("cold_full", pcm), ("warm_full", pcm)]
    shots += [(f"prefix_{i}", pcm[:frames * 2]) for i, frames in enumerate(_PREFIX_FRAMES)]
    shots.append(("final", pcm))
    for operation, sample in shots:
        started = clock()
        result = transcribe(sample)
        elapsed = round((clock() - started) * 1000)
        counts = {"output_words": len(_tokens(result))} if operation.startswith("prefix_") else score_words(reference, result)
        yield {"stage": "measurement", "operation": operation, "audio_ms": len(sample) // 32,
               "decode_ms": elapsed, **counts}


class _Worker(SyntheticASRProbe):
    """Reuse the earlier tested process-group signal, reap, and pipe-EOF guard."""

    def __init__(self, launch, request, home):
        if not isinstance(request, bytes) or not 1 <= len(request) <= 8192:
            raise LabError("Probe request exceeds its bound.")
        self._events, self._buffer = deque(), bytearray()
        self._events_read = 0
        self._final = self._cancelled = self._eof = self._closed = self._saw_descendant = False
        self._process = subprocess.Popen(
            launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            bufsize=0, start_new_session=True, close_fds=True,
            env={"HOME": home, "LANG": "C", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
        )
        self._group = self._process.pid
        self._group_owned = False
        try:
            if self._group == os.getpgrp() or os.getpgid(self._process.pid) != self._group:
                raise LabError("The isolated probe did not acquire its own process group.")
            self._group_owned = True
            os.set_blocking(self._process.stdin.fileno(), False)
            os.set_blocking(self._process.stdout.fileno(), False)
            self._write_pcm(request)
        except BaseException:
            if self._group_owned:
                self.cancel()
            else:
                self._process.kill()
                self._process.wait(timeout=2)
                self._close_pipes()
            raise

    def _parse(self, raw):
        if len(raw) > 360 or self._events_read >= 10 or self._final:
            raise LabError("The worker exceeded the bounded protocol.")
        row = json.loads(raw, object_pairs_hook=_unique_fields)
        if not isinstance(row, dict) or not isinstance(row.get("stage"), str) or row["stage"] not in {
            "offline", "measurement", "native_call", "complete", "rejected",
        }:
            raise LabError("Invalid bounded worker response.")
        if row["stage"] == "measurement":
            required = {"stage", "operation", "audio_ms", "decode_ms", "output_words"}
            if "operation" not in row or row["operation"] not in _OPERATIONS:
                raise LabError("Invalid probe metric.")
            if not row["operation"].startswith("prefix_"):
                required |= {"errors", "reference_words"}
            if set(row) != required or any(type(row[key]) is not int or not 0 <= row[key] <= 120_000
                                           for key in required - {"stage", "operation"}):
                raise LabError("Invalid probe metric.")
        elif set(row) != {"stage"}:
            raise LabError("Invalid probe control frame.")
        self._events_read += 1
        self._final = row["stage"] in ("complete", "rejected")
        self._events.append(row)

    def event(self, deadline):
        if self._closed or self._cancelled:
            return None
        while not self._events:
            data = self._read_available(deadline)
            if data is None:
                raise TimeoutError("Worker deadline exceeded.")
            if not data:
                if self._buffer:
                    raise LabError("Worker closed in a partial protocol frame.")
                return None
            self._buffer.extend(data)
            while b"\n" in self._buffer:
                line, _, rest = self._buffer.partition(b"\n")
                self._buffer = rest
                self._parse(line)
            if len(self._buffer) > 360:
                raise LabError("Worker frame exceeded its bound.")
        return self._events.popleft()

    def close_natural(self, deadline):
        if not self._final or self.event(deadline) is not None:
            raise LabError("The worker did not complete its terminal frame.")
        status = self._process.wait(timeout=max(0.01, deadline - monotonic()))
        self._close_pipes()
        if status:
            raise LabError("The probe did not complete correctly.")


def _fixed_command():
    return [str(SEATBELT), "-p", OFFLINE_PROFILE, sys.executable, "-I", "-B", SCRIPT, "--internal-worker"]


def _worker_main():
    report = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    with report, open(os.devnull, "w") as null:
        # Backend logs and native writes cannot enter the metric stream.
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)

        def emit(event):
            report.write(json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n")

        try:
            _require_seatbelt()
            _network_denied()
            emit({"stage": "offline"})
            raw = sys.stdin.buffer.read(8193)
            if len(raw) > 8192:
                raise LabError("Probe request too large.")
            request = json.loads(raw, object_pairs_hook=_unique_fields)
            if request["mode"] not in ("compare", "cancel"):
                raise LabError("Unknown probe request.")
            language = request["language"]
            if type(language) is not str or language not in FIXTURES:
                raise LabError("Unsupported fixture language.")
            root = authorize_model_shape(request["model"])
            config, weights, wav = root / "config.json", root / "weights.npz", _absolute(request["wav"])
            pins = [(config, request["config_id"]), (weights, request["weights_id"]), (wav, request["wav_id"])]
            for file, identity in pins:
                _check(file, identity)
            with wav.open("rb") as source:
                audio = read_pcm(source.read(MAX_WAV_BYTES + 1))
            _check(wav, request["wav_id"])
            if importlib.metadata.version("mlx-whisper") != PINNED_MLX_WHISPER:
                raise LabError("Installed MLX Whisper version is not pinned.")
            import numpy as np
            import mlx_whisper

            def decode(pcm):
                for file, identity in pins[:2]:
                    _check(file, identity)
                authorize_model_shape(root)
                data = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
                return str(mlx_whisper.transcribe(data, path_or_hf_repo=str(root), language=language,
                           condition_on_previous_text=False, verbose=None).get("text", "")).strip()

            if request["mode"] == "compare":
                for measurement in compare_fixture(audio, decode, language=language):
                    emit(measurement)
            else:
                decode(audio)  # Load exact model before measuring a same-process native-call boundary.
                emit({"stage": "native_call"})
                decode(audio)
            for file, identity in pins:
                _check(file, identity)
            emit({"stage": "complete"})
        except Exception:
            emit({"stage": "rejected"})
            raise SystemExit(2)


def run_lab(args):
    _require_seatbelt()  # Before reading any input or invoking a worker.
    language = args.fixture_language
    if type(language) is not str or language not in FIXTURES:
        raise LabError("Use the pinned English or Spanish speech fixture.")
    if language in FIXTURE_AUDIO_SHA256 and args.wav_sha256 != FIXTURE_AUDIO_SHA256[language]:
        raise LabError("The Spanish benchmark requires the exact published fixture WAV.")
    root = authorize_model_shape(args.model_dir)
    wav = _absolute(args.wav)
    request = {
        "model": str(root), "wav": str(wav), "language": language,
        "config_id": _scan(root / "config.json", args.config_sha256, 64 * 1024),
        "weights_id": _scan(root / "weights.npz", args.weights_sha256, MAX_MODEL_BYTES),
        "wav_id": _scan(wav, args.wav_sha256, MAX_WAV_BYTES),
    }
    cancel = None
    with tempfile.TemporaryDirectory(prefix="dexvox-offline-lab-") as home:
        packed = json.dumps({**request, "mode": "compare"}, separators=(",", ":")).encode()
        with _Worker(_fixed_command(), packed, home) as w:
            deadline = monotonic() + TIME_BUDGET
            if w.event(deadline) != {"stage": "offline"}:
                raise LabError("The worker did not verify the offline boundary.")
            rows = []
            for operation in _OPERATIONS:
                row = w.event(deadline)
                if not row or row.get("operation") != operation:
                    raise LabError("Pinned dependency, model, WAV or expected benchmark stage was rejected.")
                rows.append(row)
            if w.event(deadline) != {"stage": "complete"}:
                raise LabError("Benchmark worker did not finish.")
            w.close_natural(deadline)
        if args.check_cancel:
            packed = json.dumps({**request, "mode": "cancel"}, separators=(",", ":")).encode()
            with _Worker(_fixed_command(), packed, home) as w:
                deadline = monotonic() + TIME_BUDGET
                if w.event(deadline) != {"stage": "offline"} or w.event(deadline) != {"stage": "native_call"}:
                    raise LabError("The isolated worker did not reach the native call boundary.")
                try:
                    outcome = w.event(monotonic() + .035)
                except TimeoutError:
                    result = w.cancel()
                    cancel = {"status": "boundary_sample", "native_gpu_quiescence_verified": False,
                              **{key: result[key] for key in (
                                  "leader_reaped", "group_pipe_eof", "required_sigkill", "events_after_cancel",
                              )}}
                else:
                    if outcome != {"stage": "complete"}:
                        raise LabError("Cancellation fixture failed before a valid completion.")
                    w.close_natural(deadline)
                    cancel = {"status": "inconclusive_decode_finished", "native_gpu_quiescence_verified": False}
    return {"version": 1, "enabled": False, "offline_worker_verified": True,
            "input_identity_verified": True, "mlx_whisper": PINNED_MLX_WHISPER, "fixture_language": language,
            "method": "whole-turn and repeated bounded prefixes, not native incremental streaming",
            "measurements": rows, "cancel": cancel}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-text", action="store_true", help="Print only the neutral sentence to record locally.")
    parser.add_argument("--fixture-language", choices=tuple(FIXTURES), default="en",
                        help="Use a pinned neutral fixture; does not configure the live app.")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--wav", type=Path)
    for kind in ("config", "weights", "wav"):
        parser.add_argument(f"--{kind}-sha256")
    parser.add_argument("--check-cancel", action="store_true")
    args = parser.parse_args()
    if args.fixture_text:
        print(FIXTURES[args.fixture_language])
        return
    if not all((args.model_dir, args.wav, args.config_sha256, args.weights_sha256, args.wav_sha256)):
        parser.exit(2, "Use an existing local model and fixture WAV; provide their exact checksums.\n")
    try:
        print(json.dumps(run_lab(args), indent=2))
    except LabError as exc:
        parser.exit(2, "Probe refused: " + str(exc) + "\n")
    except (OSError, ValueError, ProbeError, TimeoutError, subprocess.TimeoutExpired):
        parser.exit(2, "Probe refused: verify Apple Silicon, effective offline sandbox, pinned dependencies and local input identities.\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--internal-worker"]:
        _worker_main()
    else:
        main()

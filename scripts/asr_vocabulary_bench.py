"""Compare Live Talk's English recognizer with and without spelling hints.

This private, file-fed lab never opens a microphone, installs a model, stores a
transcript, reads character profiles, or changes Dex Vox. Run only on a quiet
Apple Silicon host with a manually consented, saved corpus and existing pins.

Use a private schema-1 JSON object with "language": "en", "hints": [...] and
"cases": [...]. A case uses id ("clip-01"), WAV basename, sha256, hand-written
expected transcript, critical (list of spelling hints present), and group
("names" or "ordinary"). Use mono 16 kHz PCM16, 4–12 seconds, with consent for
every recording, at least two cases per group, and every hint represented.
Keep the corpus out of Git. Scores are token-normalized, so hits do not prove
capitalization; ordinary WER and unwanted hint insertions expose regressions.
Use a varied, independently chosen corpus before comparing or making changes.
"""
from collections import Counter
from dataclasses import dataclass
import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import monotonic, perf_counter

if not __package__:
    # The isolated child runs with -I and imports only this trusted checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cast_desk.asr_compare import contains, distance, words
from cast_desk.asr_vocabulary import spelling_hints
from cast_desk.engine_ports import _recognize_mlx
from scripts.asr_process_probe import ProbeError, _unique_fields
from scripts.mlx_hardware_acceptance import (
    LabError, MAX_MODEL_BYTES, MAX_WAV_BYTES, PINNED_MLX_WHISPER, SEATBELT,
    _absolute, _check, _identity, _network_denied, _require_seatbelt, _scan, _Worker,
    authorize_model_shape, read_pcm,
)
from scripts.prefix_asr_worker import _prove_no_descendants, _prove_read_only, _READ_ONLY_OFFLINE_PROFILE

SCRIPT = str(Path(__file__).resolve())
MAX_CORPUS_BYTES = 48_000
MAX_CASES = 20
REPEATS = (2, 4)
TIME_BUDGET = 120
SAFE_ID = re.compile(r"(?:clip|case)-[0-9]{1,4}\Z")
SAFE_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\.wav\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
ARMS = ("unhinted", "hinted")
COUNTS = ("target_hits", "target_total", "ordinary_edits", "ordinary_words",
          "ordinary_hint_insertions", "p50_ms", "p95_ms")


@dataclass(frozen=True)
class Case:
    pcm: bytes
    expected: tuple[str, ...]
    targets: tuple[tuple[str, ...], ...]


def _pinned_bytes(path, pin, maximum):
    """Never follow a final symlink or consume bytes after an identity change."""
    with os.fdopen(os.open(_absolute(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        before = _identity(os.fstat(source.fileno()))
        if tuple(pin) != before or not 0 < before[2] <= maximum:
            raise LabError("A pinned corpus input changed.")
        raw = source.read(before[2] + 1)
        if len(raw) != before[2] or _identity(os.fstat(source.fileno())) != before:
            raise LabError("A pinned corpus input changed.")
    _check(path, pin)
    return raw


def load_corpus(manifest, sha256, *, pin=None):
    if pin is None:
        pin = _scan(manifest, sha256, MAX_CORPUS_BYTES)
    raw = _pinned_bytes(manifest, pin, MAX_CORPUS_BYTES)
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise LabError("Corpus metadata no longer matches the supplied checksum.")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if (not isinstance(data, dict) or set(data) != {"schema", "language", "hints", "cases"}
            or type(data["schema"]) is not int or data["schema"] != 1 or data["language"] != "en"):
        raise LabError("Use the version 1 English vocabulary corpus manifest.")
    raw_hints = data["hints"]
    if not isinstance(raw_hints, list) or not 1 <= len(raw_hints) <= 8:
        raise LabError("Supply one to eight Live Talk spelling hints.")
    hints = spelling_hints([{"text": name} for name in raw_hints])
    if hints != tuple(raw_hints):
        raise LabError("Corpus hints must match Live Talk's spelling rules without substitutions.")
    normalized = tuple(words(hint) for hint in hints)
    if len(set(normalized)) != len(hints) or any(not token for token in normalized):
        raise LabError("Spelling hints must be distinct under benchmark tokenization.")
    rows = data["cases"]
    if not isinstance(rows, list) or not 4 <= len(rows) <= MAX_CASES:
        raise LabError("Supply 4 to 20 unique name and ordinary-speech cases.")
    ids, files, digests, covered, distinct_pcm = set(), set(), set(), set(), set()
    cases = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "wav", "sha256", "expected", "critical", "group"}:
            raise LabError("Each case requires the exact corpus fields and its own WAV checksum.")
        label, filename, digest = row["id"], row["wav"], row["sha256"]
        if (not isinstance(label, str) or not SAFE_ID.fullmatch(label) or label in ids
                or not isinstance(filename, str) or not SAFE_FILE.fullmatch(filename) or filename in files
                or not isinstance(digest, str) or not SHA.fullmatch(digest) or digest in digests):
            raise LabError("Use unique opaque case IDs, local WAV filenames and distinct exact checksums.")
        ids.add(label)
        files.add(filename)
        digests.add(digest)
        reference, critical, group = row["expected"], row["critical"], row["group"]
        if (not isinstance(reference, str) or not 1 <= len(reference) <= 500
                or not isinstance(critical, list) or len(critical) > len(hints)
                or any(not isinstance(term, str) or term not in hints for term in critical)
                or len(set(critical)) != len(critical) or group not in ("names", "ordinary")):
            raise LabError("Use an English reference and only supplied spelling hints as critical names.")
        expected = words(reference)
        targets = tuple(words(term) for term in critical)
        actual_names = {term for term in normalized if contains(expected, term)}
        if len(expected) < 3 or set(targets) != actual_names or ((group == "names") != bool(targets)):
            raise LabError("Annotate every target present; ordinary controls must contain no target names.")
        covered.update(targets)
        wav = manifest.parent / filename
        pcm = read_pcm(_pinned_bytes(wav, _scan(wav, digest, MAX_WAV_BYTES), MAX_WAV_BYTES))
        pcm_pin = hashlib.sha256(pcm).digest()
        if pcm_pin in distinct_pcm:
            raise LabError("Repeated audio cannot count as two different corpus cases.")
        distinct_pcm.add(pcm_pin)
        cases.append(Case(pcm, expected, targets))
    name_count = sum(bool(case.targets) for case in cases)
    if name_count < 2 or len(cases) - name_count < 2 or covered != set(normalized):
        raise LabError("Need at least two cases per group and every hint represented in the name references.")
    _check(manifest, pin)
    return tuple(cases), hints


def score_pairs(cases, hints, recognize, repeats, *, clock=perf_counter):
    """Counterbalanced same bytes, production model/settings, only hints vary."""
    if repeats not in REPEATS:
        raise LabError("Use two or four repetitions for balanced arm ordering.")
    normalized = tuple(words(hint) for hint in hints)
    counts = {arm: Counter() for arm in ARMS}
    timings = {arm: [] for arm in ARMS}

    def decode(case, arm):
        result = recognize(case.pcm, hints if arm == "hinted" else ())
        if not isinstance(result, str) or len(result) > 1000:
            raise LabError("The recognizer returned an invalid comparison result.")
        return words(result)

    # Both warm up from the same neutral PCM, excluded from all reported samples.
    warmup = next(case for case in cases if not case.targets)
    for arm in ARMS:
        decode(warmup, arm)

    for repeat in range(repeats):
        for i, case in enumerate(cases):
            for arm in ARMS if (i + repeat) % 2 == 0 else ARMS[::-1]:
                start = clock()
                got = decode(case, arm)
                milliseconds = (clock() - start) * 1000
                if not math.isfinite(milliseconds) or not 0 <= milliseconds <= TIME_BUDGET * 1000:
                    raise LabError("A benchmark sample exceeded its timing bound.")
                timings[arm].append(round(milliseconds))
                if case.targets:
                    counts[arm]["target_hits"] += sum(contains(got, term) for term in case.targets)
                    counts[arm]["target_total"] += len(case.targets)
                else:
                    counts[arm]["ordinary_edits"] += distance(case.expected, got)
                    counts[arm]["ordinary_words"] += len(case.expected)
                    counts[arm]["ordinary_hint_insertions"] += sum(contains(got, term) for term in normalized)
    for arm, elapsed in timings.items():
        series = sorted(elapsed)
        for key, probability in (("p50_ms", .5), ("p95_ms", .95)):
            counts[arm][key] = series[math.ceil(len(series) * probability) - 1]
    return {"stage": "result", "cases": len(cases),
            "names": sum(bool(case.targets) for case in cases), "repeats": repeats,
            **{arm: [counts[arm][field] for field in COUNTS] for arm in ARMS}}


def result_report(result, *, installed=False):
    if (not isinstance(result, dict) or set(result) != {"stage", "cases", "names", "repeats", *ARMS}
            or result["stage"] != "result"
            or any(type(result[key]) is not int for key in ("cases", "names", "repeats"))
            or not 4 <= result["cases"] <= MAX_CASES or not 2 <= result["names"] <= result["cases"] - 2
            or result["repeats"] not in REPEATS):
        raise LabError("The worker returned an invalid paired receipt.")
    metrics = {}
    for arm in ARMS:
        row = result[arm]
        if (not isinstance(row, list) or len(row) != len(COUNTS)
                or any(type(value) is not int or not 0 <= value <= TIME_BUDGET * 1000 for value in row)):
            raise LabError("The worker returned an invalid paired metric.")
        target_hits, target_total, edits, ordinary_words, insertions, p50, p95 = row
        names = result["names"] * result["repeats"]
        ordinary = (result["cases"] - result["names"]) * result["repeats"]
        if (not names <= target_total <= 8 * names or not 0 <= target_hits <= target_total
                or not 3 * ordinary <= ordinary_words <= 500 * ordinary or not 0 <= insertions <= 8 * ordinary
                or p50 > p95):
            raise LabError("The worker returned inconsistent paired metrics.")
        metrics[arm] = {**dict(zip(COUNTS, row)), "ordinary_wer": round(edits / ordinary_words, 4)}
    for key in ("target_total", "ordinary_words"):
        if metrics["unhinted"][key] != metrics["hinted"][key]:
            raise LabError("Both arms must score the exact same corpus.")
    return {"schema": 1, "evidence": "installed_mlx_file_fed" if installed else "synthetic_fixture",
            "language": "en", "explicitly_enabled_live": False, "paired_cases": result["cases"],
            "name_cases": result["names"], "ordinary_cases": result["cases"] - result["names"],
            "paired_samples": result["cases"] * result["repeats"], "repeats": result["repeats"],
            "timing": "warm whole-turn decode only, including tokenization, not mic-to-ear", "arms": metrics}


class _VocabularyWorker(_Worker):
    _proved_no_descendants = False

    def _signal_worker_group(self, sig):
        if self._group_owned and self._proved_no_descendants:
            # After verified no-fork/no-spawn admission, signal only the owned
            # Popen child; no stale or user-supplied PID or group is targeted.
            self._process.send_signal(sig)
            return
        super()._signal_worker_group(sig)

    def _parse(self, raw):
        if len(raw) > 360 or self._events_read >= 3 or self._final:
            raise LabError("The vocabulary worker exceeded its receipt bound.")
        row = json.loads(raw, object_pairs_hook=_unique_fields)
        if not isinstance(row, dict):
            raise LabError("Invalid vocabulary receipt.")
        if row.get("stage") == "result":
            result_report(row)
        elif row not in ({"stage": "offline"}, {"stage": "complete"}, {"stage": "rejected"}):
            raise LabError("Invalid vocabulary receipt.")
        if row == {"stage": "offline"}:
            self._proved_no_descendants = True
        self._events_read += 1
        self._final = row["stage"] in ("complete", "rejected")
        self._events.append(row)


def _worker_main():
    report = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    with report:
        os.dup2(2, 1)  # stderr already points to DEVNULL in the owned parent invocation.

        def emit(event):
            report.write(json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n")

        try:
            _require_seatbelt()
            _network_denied()
            _prove_read_only()
            _prove_no_descendants()
            emit({"stage": "offline"})
            raw = sys.stdin.buffer.read(8193)
            if len(raw) > 8192:
                raise LabError("Vocabulary worker request exceeded its bound.")
            args = json.loads(raw, object_pairs_hook=_unique_fields)
            model = authorize_model_shape(args["model"])
            model_pins = ((model / "config.json", args["config_id"]), (model / "weights.npz", args["weights_id"]))
            for path, pin in model_pins:
                _check(path, pin)
            if importlib.metadata.version("mlx-whisper") != PINNED_MLX_WHISPER:
                raise LabError("The installed MLX Whisper version is not pinned.")
            manifest = _absolute(args["manifest"])
            cases, hints = load_corpus(manifest, args["corpus_sha256"], pin=args["corpus_id"])

            def recognize(pcm, selected_hints):
                for path, pin in model_pins:
                    _check(path, pin)
                authorize_model_shape(model)
                return _recognize_mlx(pcm, model, selected_hints)

            result = score_pairs(cases, hints, recognize, args["repeats"])
            for path, pin in model_pins:
                _check(path, pin)
            authorize_model_shape(model)
            _check(manifest, args["corpus_id"])
            emit(result)
            emit({"stage": "complete"})
        except Exception:
            emit({"stage": "rejected"})
            raise SystemExit(2)


def run_installed(args):
    if not args.consent_approved:
        raise LabError("Explicit consent for all saved corpus recordings is required.")
    _require_seatbelt()
    root = authorize_model_shape(args.model_dir)
    manifest = _absolute(args.corpus)
    request = {
        "model": str(root), "manifest": str(manifest), "corpus_sha256": args.corpus_sha256,
        "config_id": _scan(root / "config.json", args.config_sha256, 64 * 1024),
        "weights_id": _scan(root / "weights.npz", args.weights_sha256, MAX_MODEL_BYTES),
        "corpus_id": _scan(manifest, args.corpus_sha256, MAX_CORPUS_BYTES),
        "repeats": args.repeats,
    }
    # Reuse the existing owned process-group cleanup and bounded pipe protocol.
    # No durable files are created; the worker's temporary HOME is private.
    launch = [str(SEATBELT), "-p", _READ_ONLY_OFFLINE_PROFILE,
              sys.executable, "-I", "-B", SCRIPT, "--internal-worker"]
    with tempfile.TemporaryDirectory(prefix="dexvox-vocabulary-ab-") as home:
        with _VocabularyWorker(launch, json.dumps(request).encode(), home) as worker:
            deadline = monotonic() + TIME_BUDGET
            if worker.event(deadline) != {"stage": "offline"}:
                raise LabError("The worker could not verify its deny-network boundary.")
            result = result_report(worker.event(deadline), installed=True)
            if worker.event(deadline) != {"stage": "complete"}:
                raise LabError("The worker did not finish a complete comparison.")
            worker.close_natural(deadline)
    return {**result, "offline_read_only_worker_verified": True,
            "mlx_whisper": PINNED_MLX_WHISPER}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-sha256", required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--weights-sha256", required=True)
    parser.add_argument("--repeats", type=int, choices=REPEATS, default=2)
    parser.add_argument("--consent-approved", action="store_true",
                        help="Attest that all saved clips are approved for this local benchmark.")
    args = parser.parse_args()
    try:
        print(json.dumps(run_installed(args), indent=2, allow_nan=False))
    except (OSError, ValueError, ProbeError, TimeoutError, subprocess.SubprocessError):
        parser.exit(2, "Benchmark refused. Verify consent, approved corpus/checksums, quiet Apple Silicon and the exact locally installed MLX model. No result was recorded.\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--internal-worker"]:
        _worker_main()
    else:
        main()

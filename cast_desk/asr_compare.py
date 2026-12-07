"""Private, same-corpus benchmark of already installed speech recognizers."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Callable
import unicodedata
import wave


MAX_CASES = 100
MAX_AUDIO_SECONDS = 15
ENGINE_NAMES = ("whisper-small", "whisper-turbo", "parakeet")
GROUPS = ("en", "es", "mixed", "names", "other")


class InvalidBenchmark(ValueError):
    """A bounded, transcript-free message suitable for a local CLI."""


@dataclass(frozen=True)
class Case:
    label: str
    wave_path: Path
    expected: tuple[str, ...]
    critical: tuple[tuple[str, ...], ...]
    group: str
    seconds: float


@dataclass(frozen=True)
class Engine:
    name: str
    adapter: str
    transcribe: Callable[[Path], str]


def words(text: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", text).casefold().translate(str.maketrans("’ʼ‘", "'''"))
    return tuple(re.findall(r"[^\W_]+(?:'[^\W_]+)*", text))


def distance(reference: tuple[str, ...], output: tuple[str, ...]) -> int:
    row = list(range(len(output) + 1))
    for i, token in enumerate(reference, 1):
        next_row = [i]
        for j, candidate in enumerate(output, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (token != candidate)))
        row = next_row
    return row[-1]


def contains(sequence: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    return any(sequence[i:i + len(phrase)] == phrase for i in range(len(sequence) - len(phrase) + 1))


def read_cases(manifest: Path) -> list[Case]:
    try:
        manifest = manifest.expanduser().resolve(strict=True)
        if manifest.stat().st_size > 256_000:
            raise InvalidBenchmark("Corpus metadata exceeds 256 KB.")
        rows = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise InvalidBenchmark("Couldn't read corpus metadata as UTF-8 JSON.") from error
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CASES:
        raise InvalidBenchmark("Corpus must contain 1 to 100 cases.")
    result, labels, paths = [], set(), set()
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidBenchmark("Each corpus entry must be a JSON object.")
        label = row.get("id")
        if not isinstance(label, str) or not re.fullmatch(r"(?:clip|case)-[0-9]{1,4}", label) or label in labels:
            raise InvalidBenchmark("Each case needs a unique opaque ID like clip-01.")
        rel = row.get("wav")
        if not isinstance(rel, str) or Path(rel).is_absolute() or Path(rel).suffix.lower() != ".wav":
            raise InvalidBenchmark(f"{label}: give a relative WAV path.")
        expected = row.get("expected")
        terms = row.get("critical", [])
        group = row.get("group", "other")
        if not isinstance(expected, str) or not 1 <= len(expected) <= 1000 or not words(expected):
            raise InvalidBenchmark(f"{label}: expected transcript must be 1–1000 characters.")
        if (not isinstance(terms, list) or len(terms) > 12 or
                any(not isinstance(t, str) or not 1 <= len(t) <= 100 or not words(t) for t in terms)):
            raise InvalidBenchmark(f"{label}: critical must list at most 12 short phrases.")
        phrase_words = tuple(words(term) for term in terms)
        if len(set(phrase_words)) != len(phrase_words) or any(not contains(words(expected), term) for term in phrase_words):
            raise InvalidBenchmark(f"{label}: each critical phrase must appear once in the critical list and in the reference.")
        if group not in GROUPS:
            raise InvalidBenchmark(f"{label}: unknown corpus group.")
        try:
            path = (manifest.parent / rel).resolve(strict=True)
            if not path.is_relative_to(manifest.parent) or path in paths or not path.is_file():
                raise InvalidBenchmark(f"{label}: WAV must be a unique file inside the corpus folder.")
            with wave.open(str(path), "rb") as wav:
                n = wav.getnframes()
                if ((wav.getcomptype(), wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != ("NONE", 1, 2, 16_000)
                        or not 4_000 <= n <= 16_000 * MAX_AUDIO_SECONDS
                        or len(wav.readframes(n)) != 2*n):
                    raise InvalidBenchmark(f"{label}: WAV must be intact mono PCM16 at 16 kHz, lasting 0.25–15 seconds.")
        except (OSError, ValueError, wave.Error, EOFError) as error:
            if isinstance(error, InvalidBenchmark):
                raise
            raise InvalidBenchmark(f"{label}: couldn't read its WAV.") from error
        labels.add(label)
        paths.add(path)
        result.append(Case(label, path, words(expected), phrase_words, group, n / 16_000))
    return result


def whisper(name: str, model: Path) -> Engine:
    model = model.expanduser().resolve()
    if not (model / "config.json").is_file() or not any(
        (model / weight).is_file() for weight in ("weights.safetensors", "weights.npz")
    ):
        raise InvalidBenchmark(f"{name}: supply an already-installed MLX model directory with config and weights.")
    # Reuse an interpreter within this benchmark invocation so already-loaded weights can be reused;
    # never rely on subprocess stderr or model output in a report.
    def transcribe(path: Path) -> str:
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        with open(os.devnull, "w") as silence, redirect_stdout(silence), redirect_stderr(silence):
            import mlx_whisper
            result = mlx_whisper.transcribe(str(path), path_or_hf_repo=str(model),
                                            condition_on_previous_text=False, verbose=None)
        return result["text"]
    return Engine(name, "in-process MLX Whisper, language autodetect", transcribe)


def parakeet(executable: Path, extra: list[str], timeout: float) -> Engine:
    executable = executable.expanduser().resolve()
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise InvalidBenchmark("parakeet: supply the path to a trusted, installed executable or local wrapper.")
    def transcribe(path: Path) -> str:
        completed = subprocess.run([str(executable), *extra, str(path)], shell=False, check=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                   timeout=timeout, env={**os.environ, "HF_HUB_OFFLINE": "1",
                                                         "TRANSFORMERS_OFFLINE": "1"})
        return completed.stdout
    return Engine("parakeet", "local executable; timing includes its invocation", transcribe)


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    return round(sorted(values)[max(0, math.ceil(len(values)*p) - 1)], 4)


def summarize(results: list[dict]) -> dict:
    valid = [r for r in results if r["status"] == "ok"]
    edits = sum(r["edits"] for r in valid)
    reference = sum(r["reference_words"] for r in valid)
    terms = sum(r["critical_total"] for r in valid)
    seconds = sum(r["audio_seconds"] for r in valid)
    elapsed = [r["elapsed_seconds"] for r in valid]
    return {"success": len(valid), "failed": len(results) - len(valid), "edits": edits,
            "scored_words": reference, "wer": round(edits/reference, 4) if reference else None,
            "critical_hits": sum(r["critical_hits"] for r in valid), "critical_total": terms,
            "p50_seconds": percentile(elapsed, .50), "p95_seconds": percentile(elapsed, .95),
            "real_time_factor": round(sum(elapsed)/seconds, 4) if seconds else None}


def compare(cases: list[Case], engines: list[Engine], repetitions: int = 1,
            warmup: bool = True, clock: Callable[[], float] = time.perf_counter) -> dict:
    if not cases or not engines or not 1 <= repetitions <= 5:
        raise InvalidBenchmark("Provide cases and engines, with 1 to 5 repetitions.")
    if len({engine.name for engine in engines}) != len(engines):
        raise InvalidBenchmark("An engine can only appear once in a comparison.")
    report: dict = {"version": 1, "cases": len(cases), "repetitions": repetitions, "engines": {}}
    successful: dict[str, set[tuple[str, int]]] = {}
    for engine in engines:
        def sample(case: Case) -> tuple[tuple[str, ...] | None, float]:
            start = clock()
            try:
                raw = engine.transcribe(case.wave_path)
                if not isinstance(raw, str) or len(raw) > 8_000:
                    raise TypeError("invalid adapter output")
                output = words(raw)
            except Exception:
                # Model/command errors can contain the utterance, path, or local configuration.
                output = None
            return output, max(0.0, clock() - start)

        cold = None
        if warmup:
            output, elapsed = sample(cases[0])
            cold = {"status": "ok" if output is not None else "error", "seconds": round(elapsed, 4)}
        results = []
        for run in range(repetitions):
            for case in cases:
                output, elapsed = sample(case)
                r = {"id": case.label, "group": case.group, "run": run + 1, "audio_seconds": case.seconds,
                     "elapsed_seconds": round(elapsed, 6), "status": "error" if output is None else "ok"}
                if output is not None:
                    r.update(edits=distance(case.expected, output), reference_words=len(case.expected),
                             critical_total=len(case.critical), critical_hits=sum(contains(output,t) for t in case.critical))
                results.append(r)
        successful[engine.name] = {(r["id"], r["run"]) for r in results if r["status"] == "ok"}
        report["engines"][engine.name] = {
            "adapter": engine.adapter, "warmup": cold, "all_results": summarize(results), "runs": results,
            "groups": {g: summarize([r for r in results if r["group"] == g])
                       for g in GROUPS if any(r["group"] == g for r in results)}}
    shared = set.intersection(*successful.values())
    report["paired_samples"] = len(shared)
    for stats in report["engines"].values():
        paired = [r for r in stats["runs"] if (r["id"], r["run"]) in shared]
        stats["paired_results"] = summarize(paired)
        stats["paired_groups"] = {g: summarize([r for r in paired if r["group"] == g]) for g in stats["groups"]}
    return report


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("--whisper-small", type=Path, metavar="LOCAL_MODEL_DIR")
    p.add_argument("--whisper-turbo", type=Path, metavar="LOCAL_MODEL_DIR")
    p.add_argument("--parakeet-exec", type=Path, metavar="LOCAL_EXECUTABLE")
    p.add_argument("--parakeet-arg", action="append", default=[], help="Local adapter argument; repeat with = for flags.")
    p.add_argument("--parakeet-timeout", type=float, default=30.0)
    p.add_argument("--repetitions", type=int, default=1)
    p.add_argument("--no-warmup", action="store_true", help="Include cold invocation in the corpus totals.")
    a = p.parse_args(argv)
    if not 1 <= a.parakeet_timeout <= 120:
        p.error("--parakeet-timeout must be in [1, 120] seconds.")
    if a.whisper_small and a.whisper_turbo and a.whisper_small.resolve() == a.whisper_turbo.resolve():
        p.error("Small and Turbo must use different local model directories.")
    if a.parakeet_arg and not a.parakeet_exec:
        p.error("--parakeet-arg requires --parakeet-exec.")
    try:
        engines = [whisper(name, path) for name, path in zip(ENGINE_NAMES, (a.whisper_small, a.whisper_turbo)) if path]
        if a.parakeet_exec:
            engines.append(parakeet(a.parakeet_exec, a.parakeet_arg, a.parakeet_timeout))
        if len(engines) < 2:
            raise InvalidBenchmark("Select at least two installed recognizers.")
        report = compare(read_cases(a.manifest), engines, a.repetitions, not a.no_warmup)
    except InvalidBenchmark as error:
        p.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))
    if report["paired_samples"] != report["cases"] * report["repetitions"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

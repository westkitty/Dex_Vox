#!/usr/bin/env python3
"""Score private, text-free Dex Vox receipts; fixtures cannot pass the hardware gate."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import platform
import re
import sys
import time

SOAK_MS = 30 * 60 * 1000
MAX_INPUT = 2_000_000
SESSION_FIELDS = frozenset({
    "kind", "session_id", "outcome", "source", "duration_ms",
    "platform", "machine", "audio_path", "measurement", "receipt_version",
})
TURN_FIELDS = frozenset({"kind", "session_id", "turn_id", "outcome", "mic_to_ear_ms", "elapsed_ms"})
OUTCOMES = frozenset({"played", "played_unmeasured", "interrupted", "failed"})
ARM_MAC = ("Darwin", "arm64")
HARDWARE_METHODS = frozenset({"web-audio-output-clock", "acoustic-loopback"})


class BadReceipt(ValueError):
    """An input is incomplete, malformed, or contains fields beyond its privacy contract."""


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise BadReceipt("Duplicate JSON field.")
        value[key] = item
    return value


def load_records(path: Path):
    with path.open("rb") as file:
        raw = file.read(MAX_INPUT + 1)
    if not raw or len(raw) > MAX_INPUT:
        raise BadReceipt("Expected a nonempty receipt no larger than 2 MB.")
    try:
        text = raw.decode("utf-8")
        read = lambda x: json.loads(x, object_pairs_hook=unique_object)
        records = read(text) if text.lstrip().startswith("[") else [
            read(line) for line in text.splitlines() if line.strip()
        ]
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        # Never echo an invalid receipt, even on a parse failure.
        raise BadReceipt("Expected a UTF-8 JSON array or JSONL of timing records.") from error
    if not 2 <= len(records) <= 10_001:
        raise BadReceipt("Expected exactly one session and 1–10,000 turn records.")
    return records


def bounded_int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def validate_records(records):
    if not isinstance(records, list) or not 2 <= len(records) <= 10_001:
        raise BadReceipt("Expected exactly one session and 1–10,000 turn records.")
    session, turns = None, {}
    for row in records:
        if not isinstance(row, dict):
            raise BadReceipt("A timing row is not a JSON object.")
        sid = row.get("session_id")
        if not isinstance(sid, str) or not re.fullmatch("[a-f0-9]{32}", sid):
            raise BadReceipt("Missing opaque session ID.")
        if row.get("kind") == "session":
            required = SESSION_FIELDS - {"measurement", "receipt_version"}
            if not required <= row.keys() <= SESSION_FIELDS or session is not None:
                raise BadReceipt("Expected a single allowlisted session record.")
            if row.get("outcome") != "closed" or not bounded_int(row.get("duration_ms"), 1, 86_400_000):
                raise BadReceipt("Expected a closed session with a bounded duration.")
            if not bounded_int(row.get("receipt_version",1),1,2):
                raise BadReceipt("Unknown receipt version.")
            hardware = row.get("source") == "hardware"
            if hardware:
                method = row.get("measurement", "web-audio-output-clock")
                if (row.get("audio_path") != "physical" or
                        (row["platform"], row["machine"]) != ARM_MAC or
                        not isinstance(method, str) or method not in HARDWARE_METHODS):
                    raise BadReceipt("Hardware requires physical Apple Silicon I/O and an allowed measurement.")
            elif (row.get("source") != "synthetic" or row.get("audio_path") != "fixture" or
                  row.get("measurement", "fixture") != "fixture"):
                raise BadReceipt("Synthetic receipts must identify fixture audio and measurements.")
            if (not isinstance(row["platform"], str) or row["platform"] not in {"Darwin", "Linux", "Windows"} or
                    not isinstance(row["machine"], str) or row["machine"] not in {"arm64", "aarch64", "x86_64", "AMD64"}):
                raise BadReceipt("Platform and architecture must use recognized values.")
            session = row
        elif row.get("kind") == "turn":
            required = TURN_FIELDS - {"mic_to_ear_ms", "elapsed_ms"}
            if not required <= row.keys() <= TURN_FIELDS:
                raise BadReceipt("Unexpected turn field; text, audio and model metadata are never accepted.")
            turn_id, outcome = row.get("turn_id"), row.get("outcome")
            if (not bounded_int(turn_id, 1, 100_000_000) or turn_id in turns or
                    not isinstance(outcome, str) or outcome not in OUTCOMES):
                raise BadReceipt("Expected a unique positive turn ID and recognized outcome.")
            if outcome == "played":
                if not bounded_int(row.get("mic_to_ear_ms"), 1, 120_000):
                    raise BadReceipt("Every played turn needs a valid end-of-speech to output measurement.")
            elif "mic_to_ear_ms" in row:
                raise BadReceipt("Do not give a played latency to an interrupted or failed turn.")
            turns[turn_id] = row
        else:
            raise BadReceipt("Unknown receipt record kind.")
    if not session or not turns or any(r["session_id"] != session["session_id"] for r in turns.values()):
        raise BadReceipt("Session and turns must belong to one run.")
    for r in turns.values():
        if r["outcome"]=="played_unmeasured" and session.get("receipt_version",1)<2:
            raise BadReceipt("An unmeasured playback requires receipt version 2.")
        if "elapsed_ms" in r or session["source"] == "hardware":
            if not bounded_int(r.get("elapsed_ms"), 1, session["duration_ms"]):
                raise BadReceipt("A hardware turn needs a timestamp inside its own session.")
        if r.get("mic_to_ear_ms", 0) > r.get("elapsed_ms", session["duration_ms"]):
            raise BadReceipt("A turn latency cannot exceed its own elapsed time.")
    return session, list(turns.values())


def nearest_rank(values, percentile):
    # Nearest rank does not hide an outlier through percentile interpolation.
    return values[math.ceil(len(values) * percentile) - 1] if values else None


def evaluate(records, *, mode, attested=False, observed_ms=None, require_acoustic=False):
    s, turns = validate_records(records)
    expected = "hardware" if mode == "hardware" else "synthetic"
    if s["source"] != expected:
        raise BadReceipt("Synthetic and hardware receipts cannot be substituted.")
    counts = Counter(r["outcome"] for r in turns)
    latencies = sorted(r["mic_to_ear_ms"] for r in turns if r["outcome"] == "played")
    p50, p95 = (nearest_rank(latencies, p) for p in (.50, .95))
    method = s.get("measurement", "web-audio-output-clock" if mode == "hardware" else "fixture")
    checks = {
        "played_turns": counts["played"] >= (24 if mode == "hardware" else 2),
        "interrupted_turns": counts["interrupted"] >= (3 if mode == "hardware" else 1),
        "no_failed_turns": not counts["failed"],
        "all_played_turns_measured": not counts["played_unmeasured"],
        "p50_at_most_1000_ms": p50 is not None and p50 <= 1_000,
        "p95_at_most_2000_ms": p95 is not None and p95 <= 2_000,
    }
    if mode == "hardware":
        checks["operator_attested_physical_io"] = attested is True
        # Require real activity throughout the first half hour, not an early burst and idle timer.
        played_by_window = Counter((r["elapsed_ms"] - 1)//300_000 for r in turns if r["outcome"] == "played")
        checks["played_in_each_five_minute_window"] = all(played_by_window[i] >= 2 for i in range(6))
        checks["session_at_least_30_minutes"] = s["duration_ms"] >= SOAK_MS
        checks["observer_at_least_30_minutes"] = bounded_int(observed_ms, SOAK_MS, 86_400_000)
        checks["session_duration_consistent_with_observer"] = (
            bounded_int(observed_ms, 1, 86_400_000)
            and s["duration_ms"] <= observed_ms + 5_000
        )
        if require_acoustic:
            checks["acoustic_latency_required"] = method == "acoustic-loopback"
    passed = all(checks.values())
    return {
        "status": "pass" if passed else "fail",
        "evidence": ("synthetic_only" if mode == "fixture" else
                     "apple_silicon_acoustic" if method == "acoustic-loopback" else
                     "apple_silicon_output_clock_estimate"),
        "hardware_gate_passed": mode == "hardware" and passed,
        "duration_ms": s["duration_ms"], "observed_ms": observed_ms, "measurement": method,
        "played": counts["played"]+counts["played_unmeasured"], "measured_played": counts["played"],
        "played_unmeasured": counts["played_unmeasured"], "interrupted": counts["interrupted"], "failed": counts["failed"],
        "p50_ms": p50, "p95_ms": p95, "max_ms": latencies[-1] if latencies else None,
        "checks": checks,
    }


def synthetic_fixture():
    sid = "0" * 32
    return [
        {"kind": "session", "session_id": sid, "outcome": "closed", "source": "synthetic",
         "duration_ms": 5000, "platform": "Linux", "machine": "x86_64", "audio_path": "fixture",
         "measurement": "fixture"},
        {"kind": "turn", "session_id": sid, "turn_id": 1, "outcome": "played", "mic_to_ear_ms": 750},
        {"kind": "turn", "session_id": sid, "turn_id": 2, "outcome": "interrupted"},
        {"kind": "turn", "session_id": sid, "turn_id": 3, "outcome": "played", "mic_to_ear_ms": 1005},
    ]


def observe_soak(path, require_acoustic):
    if (platform.system(), platform.machine()) != ARM_MAC:
        raise BadReceipt("Start the hardware observer on the Apple Silicon Mac running Dex Vox.")
    if path.exists() or not path.parent.is_dir():
        raise BadReceipt("Choose a fresh receipt filename in an existing private folder.")
    began = time.monotonic()
    print("Observer started. Open Live Talk now. Use a real microphone and headphones/speakers.", file=sys.stderr)
    print("After 30 minutes of sustained use, end the call and export the timing receipt to the chosen path.", file=sys.stderr)
    last_notice = -1
    while True:
        elapsed = time.monotonic() - began
        if path.exists():
            if elapsed * 1000 < SOAK_MS:
                raise BadReceipt("Receipt appeared before 30 minutes elapsed. Start a fresh run.")
            return evaluate(load_records(path), mode="hardware", attested=True,
                            observed_ms=int(elapsed * 1000), require_acoustic=require_acoustic)
        if elapsed > 45 * 60:
            raise BadReceipt("No closed-session receipt received within 45 minutes.")
        minute = int(elapsed / 60)
        if minute != last_notice:
            print(f"Elapsed: {minute} minute(s).", file=sys.stderr)
            last_notice = minute
        time.sleep(2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("fixture", help="Score deterministic synthetic evidence only.")
    fixture.add_argument("receipt", nargs="?", type=Path)
    soak = commands.add_parser("soak", help="Observe one live 30-minute Apple Silicon call.")
    soak.add_argument("--receipt", type=Path, required=True)
    soak.add_argument("--attest-physical-io", action="store_true",
                      help="Attest real speech, physical output, no mocks or sleep; only use on the actual Mac.")
    soak.add_argument("--require-acoustic", action="store_true",
                      help="Require independent acoustic loopback, not a browser output estimate.")
    args = parser.parse_args(argv)
    try:
        if args.command == "fixture":
            report = evaluate(load_records(args.receipt) if args.receipt else synthetic_fixture(), mode="fixture")
        else:
            if not args.attest_physical_io:
                raise BadReceipt("Explicit operator attestation is required.")
            report = observe_soak(args.receipt, args.require_acoustic)
        print(json.dumps(report, indent=2))
        return 0 if report["status"] == "pass" else 1
    except BadReceipt as error:
        print(f"Invalid release receipt: {error}", file=sys.stderr)
        return 2
    except OSError:
        print("Receipt file could not be read.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Run cancelled; no hardware result.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Summarize an owner-run short Dex Vox check; never opens a device or scores a release."""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import sys

if __package__:
    from .voice_release_gate import BadReceipt, load_records, nearest_rank, validate_records
else:
    from voice_release_gate import BadReceipt, load_records, nearest_rank, validate_records


def summarize(records):
    session,turns=validate_records(records)
    if (session["source"]!="hardware" or session.get("receipt_version")!=2
            or session.get("measurement")!="web-audio-output-clock"):
        raise BadReceipt("Use the current production app's physical-I/O timing export, not a fixture or acoustic report.")
    counts=Counter(row["outcome"] for row in turns)
    latencies=sorted(row["mic_to_ear_ms"] for row in turns if row["outcome"]=="played")
    complete=bool(latencies) and not counts["played_unmeasured"]
    return {
        "status":"receipt_metadata_validated",
        "scope":"short owner check; not physical release acceptance",
        "measurement":"browser_output_clock_estimate",
        "duration_ms":session["duration_ms"],
        "completed_replies":counts["played"]+counts["played_unmeasured"],
        "timed_replies":counts["played"],
        "output_clock_summary":{
            "measured_replies":len(latencies),
            "all_completed_replies_measured":complete,
            "p50_ms":nearest_rank(latencies,.50) if complete and len(latencies)>=5 else None,
            "p95_ms":nearest_rank(latencies,.95) if complete and len(latencies)>=20 else None,
        },
        "recorded_interruptions":counts["interrupted"],
        "failed_turns":counts["failed"],
        "caption_routing_echo_and_mic_off_require_manual_observation":True,
        "physical_io_independently_verified":False,
        "hardware_release_gate_passed":False,
    }


def main(argv=None):
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("receipt",type=Path,help="Timing file manually downloaded after End conversation.")
    args=parser.parse_args(argv)
    try:
        if not args.receipt.is_file():
            raise OSError("Not a regular receipt file.")
        print(json.dumps(summarize(load_records(args.receipt)),sort_keys=True))
    except BadReceipt as error:
        print(f"Invalid timing receipt: {error}",file=sys.stderr)
        return 2
    except OSError:
        print("Timing receipt could not be read.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())

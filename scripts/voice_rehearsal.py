"""Run the explicit synthetic conversation suite without the live app."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cast_desk.rehearsal import run_suite
from cast_desk.studio import Problem


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite",type=Path,default=Path(__file__).with_name("rehearsal-v1.json"))
    args=parser.parse_args()
    try:
        with args.suite.open("rb") as f:
            raw=f.read(12289)
        if len(raw)>12288:
            raise Problem("Rehearsal suite exceeds 12 KiB.")
        report=run_suite(json.loads(raw))
    except (OSError,ValueError,Problem) as error:
        parser.exit(2,"Invalid rehearsal suite. Supply a version 1 fixture JSON file.\n")
    print(json.dumps(report,indent=2))
    return int(any(case["status"]!="pass" for case in report["cases"]))


if __name__=="__main__":
    raise SystemExit(main())

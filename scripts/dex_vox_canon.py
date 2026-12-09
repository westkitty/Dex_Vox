#!/usr/bin/env python3
"""Apply a local private canon checklist to one reply supplied over stdin."""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cast_desk.canon_checks import MAX_REPLY, review

MAX_CONTRACT_BYTES = 65_536


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def load_contract(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as incoming:
        info = os.fstat(incoming.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Use a regular contract file readable only by your user (chmod 600).")
        if info.st_size > MAX_CONTRACT_BYTES:
            raise ValueError("The canon contract exceeds 64 KiB.")
        raw = incoming.read(MAX_CONTRACT_BYTES + 1)
    if len(raw) > MAX_CONTRACT_BYTES:
        raise ValueError("The canon contract exceeds 64 KiB.")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicate_keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", required=True, help="Path to an owner-only JSON rule file")
    args = parser.parse_args()
    try:
        contract = load_contract(args.contract)
        result = review(contract, sys.stdin.read(MAX_REPLY + 1))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        parser.exit(2, "Couldn't read the local contract or reply. Check the path, format and encoding.\n")
    except ValueError as problem:
        parser.exit(2, f"{problem}\n")
    print(json.dumps(result, indent=2))
    return int(bool(result["findings"]))


if __name__ == "__main__":
    sys.exit(main())

"""Refresh/check canon-review.js's generated Python 3.12 Unicode 15.0 tables."""
import argparse
import json
from pathlib import Path
import unicodedata


def ranges(values):
    result = []
    for code in values:
        if result and code == result[-1][1] + 1:
            result[-1][1] = code
        else:
            result.append([code, code])
    return result


def data():
    cp = range(0x110000)
    for label, value in (
        ("FOLD", [(i, chr(i).casefold()) for i in cp if chr(i) != chr(i).casefold()]),
        ("WORD", ranges(i for i in cp if chr(i).isalnum())),
        ("UNASSIGNED", ranges(i for i in cp if unicodedata.category(chr(i)) == "Cn")),
    ):
        yield f"const {label} = {json.dumps(value, ensure_ascii=True, separators=(',', ':'))};\n"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    if unicodedata.unidata_version != "15.0.0":
        p.error("Use Python 3.12 with Unicode 15.0.0.")
    file = Path(__file__).resolve().parents[1] / "cast_desk" / "canon-review.js"
    original = file.read_text()
    prefix, remainder = original.split("// BEGIN GENERATED UNICODE\n", 1)
    _, suffix = remainder.split("// END GENERATED UNICODE", 1)
    target = prefix + "// BEGIN GENERATED UNICODE\n" + "".join(data()) + "// END GENERATED UNICODE" + suffix
    if args.check:
        raise SystemExit(0 if original == target else "Run this script without --check to refresh the tables.")
    file.write_text(target)

#!/usr/bin/env bash
# Browser fixture, not real hardware or likeness acceptance. No persistent artifacts.
set -euo pipefail
cd "$(dirname "$0")/.."
work="$(mktemp -d)"
pid=""
trap '[[ -z "$pid" ]] || { kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; }; rm -f "$work"/fake-input.wav "$work"/fixture.log; rmdir "$work"' EXIT

# Alternating bursts and silence trigger exactly the same browser capture path as speech.
# This contains no text, actual voice or copyrighted source.
python3 - "$work/fake-input.wav" <<'PY'
import math
import struct
import sys
import wave

rate = 48_000
parts = [(0.3, False), (0.9, True), (2.5, False), (0.9, True), (3.0, False)]
with wave.open(sys.argv[1], "wb") as target:
    target.setparams((1, 2, rate, 0, "NONE", "not compressed"))
    for seconds, tone in parts:
        count = round(rate*seconds)
        if tone:
            target.writeframes(b"".join(struct.pack("<h", round(7600*math.sin(2*math.pi*147*i/rate)))
                                        for i in range(count)))
        else:
            target.writeframes(bytes(2*count))
PY
port="$(python3 - <<'PY'
import socket
with socket.socket() as s:
    s.bind(("127.0.0.1",0))
    print(s.getsockname()[1])
PY
)"
export DEX_TEST_URL="http://127.0.0.1:$port"
export MIC_FIXTURE="$work/fake-input.wav"

fixture=tests/live_fixture_server.py
if [[ "${DEX_SPOKEN_REAL_PROTOCOL:-0}" == 1 ]]; then
    fixture=tests/spoken_translation_fixture.py
fi
if [[ "${DEX_SPOKEN_ROUNDTABLE:-0}" == 1 ]]; then
    fixture=tests/roundtable_app_fixture.py
    export DEX_ROUNDTABLE_URL="$DEX_TEST_URL"
fi
PYTHONPATH=".:tests" python3 "$fixture" "$port" >"$work/fixture.log" 2>&1 &
pid=$!
ready=0
for ((i=0;i<200;i++)); do
    if ! kill -0 "$pid" 2>/dev/null; then cat "$work/fixture.log" >&2; exit 1; fi
    if curl --silent --fail --noproxy '*' "$DEX_TEST_URL/" -o /dev/null; then ready=1; break; fi
    sleep 0.1
done
if [[ "$ready" != 1 ]]; then echo "Synthetic Live Talk fixture did not start." >&2; exit 1; fi
node "${1:-tests/live_browser.cjs}"

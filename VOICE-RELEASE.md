# Dex Vox voice release checks

A green CI build is not hardware acceptance. It uses temporary synthetic sound and deterministic replies. It establishes that a reply can move from microphone input to playback and acknowledgement without using a real voice profile, but does not certify a character likeness, physical audio routing, Bluetooth recovery, echo cancellation, or real latency.

## Privacy-independent regression

From the repository root:

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 scripts/voice_release_gate.py fixture
```

The GitHub workflow also runs local Chromium checks for ordinary playback, headphone barge-in, reconnection, call settings and the downloadable timing receipt. It uses a generated tone/silence microphone input; no custom voices, live mic, vendor APIs, credentials, saved dialogue, production recordings or downloaded model weights. The normal voice-approval gate remains in place. Browser fixtures enable test voices only on their temporary loopback server. Install NumPy to exercise the mock native MLX startup tests; no MLX model is required for CI.

To run the optional browser check locally on a machine with Playwright and Chromium available, set `NODE_PATH` to the directory containing Playwright and `CHROMIUM` to the actual Chromium executable, then:

```sh
bash scripts/voice_browser_ci.sh
DEX_LONG_REPLY=1 bash scripts/voice_browser_ci.sh
DEX_RECOVERY_TEST=1 bash scripts/voice_browser_ci.sh
bash scripts/voice_browser_ci.sh tests/voice_receipt_browser.cjs
bash scripts/voice_browser_ci.sh tests/live_settings_browser.cjs
```

The browser fixture server needs FFmpeg with the flite filter on Linux. It puts the microphone test WAV and server log in a temporary directory and removes them when the test exits. Synthetic timing reports always have `hardware_gate_passed: false`.

## One 30-minute physical acceptance run

1. On the **Apple Silicon Mac running Dex Vox**, open the production app with already-installed STT/LLM engines and a manually prepared voice that you approved by ear. Don't use fixture mode. Use the regular local Brave page, not a background tab. Use wired headphones for an initial repeatable run; check Bluetooth and speakers separately if that is how you will use it. Make sure no voice-design job is still queued.
2. In another Terminal window **in the repository**, give the observer a new private output folder and a fresh file to watch:

   ```sh
   RUN_DIR="$(mktemp -d "$HOME/dex-vox-soak.XXXXXXXX")"
   printf 'Save the browser timing download as: %s\n' "$RUN_DIR/timing.json"
   python3 scripts/voice_release_gate.py soak --attest-physical-io --receipt "$RUN_DIR/timing.json"
   ```

   The flag attests that you actually used a physical microphone/output, not a prerecorded fixture, and that the machine stayed awake. Do not use it for simulations. The observer starts before the call, requires a newly written receipt, and exits after 45 minutes if no result arrives.
3. Start one Live Talk session. Make at least **24 fully played turns** and **three deliberate interruptions**. Aim for four completed replies in *each* five-minute window, so the run is spread across the full half hour. Ask fresh questions, insert short thinking pauses, wait until the voice completes most turns, and interrupt at different points during three replies. Keep the conversation open for at least 30 minutes, measured from call start, not merely the observer countdown. Listen for clipped ends, late speech, audible replay or self-transcription. End the call and check the mic is off.
4. In **Audio, conversation and privacy settings → Call diagnostics**, use **Download timing report** and place the completed download at the file printed in Terminal. If Brave saved it in Downloads, move that downloaded file to the indicated private path. Do not edit, merge or repost receipts. The observer will print a redacted JSON summary, including duration, counts, p50, p95, maximum latency, evidence type, and individual passed/failed checks. The process returns `0` for pass, `1` for failed thresholds, `2` for invalid or missing evidence.
5. Review failures before another run. The gate requires at least two fully played turns per five-minute window, the minimum turn counts above, zero failed turns, **p50 ≤ 1,000 ms and p95 ≤ 2,000 ms**. Interruptions are counted, but are not included in the played-latency percentiles. Also note whether the test voice actually sounded right; approval by ear is a separate decision.

The browser timing measures from the final detected speech frame to the estimated audio output time. It includes turn-end silence, transport, speech recognition, model generation, synthesis and browser playback setup. The UI and the gate call this an **output-clock estimate**, not an acoustically recorded mic-to-ear result. The strict `--require-acoustic` option will not accept the normal browser timing file; use it only with an independently measured acoustic receipt in the documented format. No physical run is claimed until that run really happens.

## Receipt boundary

Use a JSON array or JSONL (one object per line). Only flat, explicitly named fields are accepted:

- Session: `kind: "session"`, opaque 32-character lowercase hexadecimal `session_id`, `outcome: "closed"`, `source`, `duration_ms`, `platform`, `machine`, `audio_path`, optional `measurement`.
- Turn: `kind: "turn"`, the same `session_id`, unique positive `turn_id`, `outcome: "played" | "interrupted" | "failed"`, and integer `elapsed_ms` measured against start of session (required for hardware). `mic_to_ear_ms` is an integer present **only** on played turns.
- Apple Silicon hardware values: `source: "hardware"`, `platform: "Darwin"`, `machine: "arm64"`, `audio_path: "physical"`; `measurement: "web-audio-output-clock"` (normal app) or `"acoustic-loopback"` (independent measurement). In fixture mode set `source: "synthetic"`, `audio_path: "fixture"`, and `measurement: "fixture"`.

No audio, transcripts, prompts, account data, engine/voice IDs, device labels or timestamps from a wall clock belong in the report. The observer and operator attest the environment; the format does not cryptographically prove microphone provenance.

**Receipt version 2.** A played reply without a usable output timestamp is
`played_unmeasured`, not a render/playback failure. It contributes no latency
sample and does not pass the measurement-coverage gate. The measured case
submits the optional browser estimate in the same request as the playback
acknowledgement; clicking End does not have to wait before releasing the mic.
Version 1 receipts are still accepted. Only a separate attested acoustic test
can verify the physical end-to-end timing.

A cold model gets a bounded first-output window (110 seconds). After the first
nonblank model output, the original 45-second stream idle limit resumes. End
or Interrupt closes the local model socket; no automatic retries, warmup or
keep-alive are added by this path. Measure cold and hot starts separately.
Passing the scaled loopback fixture does not establish a physical latency target.


### Run a scripted conversation rehearsal

From the repository root, run `python3 scripts/voice_rehearsal.py`. The
included version 1 suite checks recognition review and discard, preservation of
acknowledged context across hold, and no-history text. It exercises the real
conversation state machine with deterministic substitute engines, never the
live model, microphone, voice shelf, or production profiles. A pass here is
not a voice audition or a latency measurement.

For a new regression case, copy `scripts/rehearsal-v1.json` and pass it as
`--suite path/to/fixture.json`. Use short synthetic messages. A suite accepts
up to 12 named cases, 18 steps per case, and 12 KiB. Operations send fixture
text or recognition, wait for the expected event, confirm or discard a draft,
hold or resume, acknowledge a reply, and assert model input, call count, or
acknowledged history count. The CLI returns a nonzero exit status for failure;
its report does not print message text or audio.

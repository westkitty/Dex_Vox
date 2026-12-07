# Dex Vox: twenty-upgrade checkpoint

This extends the existing local Cast Desk branch. No replacement voice is included. Test voices are explicit, non-production fixtures. Public main, model weights, recorder input, private canon, and personal conversations were not changed or bundled.

| # | Upgrade | Verification or remaining condition |
|---|---|---|
| 1 | Mic-to-ear release budget | Browser records last voiced frame to estimated Web Audio output, and the gate checks p50 ≤ 1 s / p95 ≤ 2 s. Physical run still required; not a claim that DexDiffusion meets it. |
| 2 | Adjustable turn end | Quick, balanced, relaxed and explicit Finish turn in the Live Talk microphone path. Browser fixture. |
| 3 | Interrupt | Speech barge-in only in headphone mode; button on speakers. Simulated input acceptance, not physical echo certification. |
| 4 | Stale reply rejection | Server generation and client epoch guard synthesis, buffering, decoding and playback. Old ACKs do not add history. |
| 5 | Actual reply completion | Server holds active state through playback ACK; receipt cannot silently drop an acknowledged unmeasured turn. |
| 6 | Clean local startup | In-memory pinned Whisper warm-up replaces missing question.wav, fails closed for missing weights. |
| 7 | Audio devices | Pick available inputs and supported output sinks. Device loss closes capture safely and allows restart. Actual Bluetooth switching not claimed. |
| 8 | Reconnect | Invalidate the uncertain reply before resuming; do not replay or resubmit it. |
| 9 | Explicit warm session | Opt-in model warmup, locally verified Ollama load, 90-second keep-alive and idle conversation expiry. No intervention with other apps' models. |
| 10 | Diagnostics | Separate on-demand timing and engine readback. No text, audio, or reusable session token in timing export. |
| 11 | STT A/B | Same opaque private corpus across existing Whisper Small, Turbo and an explicit local Parakeet adapter. Accuracy, critical names and latency; no auto-download or auto-switch. |
| 12 | Pronunciation | Per-character editable spoken forms, punctuation-aware matching; source text preserved. |
| 13 | Voice ≠ character | Approved binding remains independent of character instructions, pinned by exact profile/engine/revision at call start. |
| 14 | Matched audition | Compare the exact candidate to an owner WAV at matched active RMS. Reference stays in browser; A/B does not approve. |
| 15 | Isolated personas | Per-character prompt, pronunciations, approved voice slot, and session state. |
| 16 | Continuity recaps | Named manual notes, edit or delete, explicitly select for a session; no silent recall from other characters. |
| 17 | Privacy | No history option and explicit per-character export/delete. Recording Desk audio and independent DexDiffusion output are not deleted. |
| 18 | Per-session model | Exact installed tag only, plus independent loaded readback. No cloud or downloaded fallback. |
| 19 | Transcript fallback | Continue without microphone/audio in the same session after an explicit handover; fresh text-only entry also works. |
| 20 | CI and hardware acceptance | Content-free fixture CI and separate runnable 30-minute Apple Silicon acceptance gate. A successful CI run does not certify physical hardware. |

Three real checks remain deliberately separate: approve one saved voice by ear, A/B the existing recognizers with an owner corpus if the comparison is wanted, and run the 30-minute release gate on the physical Mac. Do not promote a stand-in, estimate the result, or rename a simulated run as hardware evidence.

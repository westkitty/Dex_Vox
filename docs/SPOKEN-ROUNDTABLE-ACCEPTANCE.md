# Spoken roundtable: acceptance boundary

**The app still exposes text-only Director Mode.** No microphone, physical
playback, model continuation, browser control, or spoken route was enabled.

The isolated two-character lane is in `cast_desk/spoken_roundtable.py`. It
accepts only explicit typed cues, in the selected order, and verifies two
distinct, manually listened-to bindings and upstream-approved profiles at
admission. It rechecks both exact profile identities before and after each
synthesis and before handing off audio. Audio still goes through the existing
Shelf fingerprint, engine, checksum and WAV checks. Changed voices, wrong
receipts and test-voice fallback are refused, not replaced.

A current-turn claim happens once. The round advances only after the one output
owner confirms the exact generation, sample count and checksum. An interrupt
invalidates every old receipt. If the old renderer is running or output was
claimed, a new turn is refused until the old worker and, when applicable,
the output owner confirm drain. This contract does not itself stop a browser
audio device: a future integration must act on the token, clear and drain
scheduled output, and acknowledge completion from the trusted playback path.

Local verification without a model, microphone or network:

```sh
python -m unittest discover -s tests -p test_spoken_roundtable.py
```

Before enabling any spoken mode: obtain owner approval of both real voices and
app interaction; prove exact speaker attribution, device playback and global
interruption on the actual MacBook/Big Mac path; prove real browser drain,
headphone/speaker behavior, missing voice and disconnect recovery, end/pause
teardown, and no retry or audio bleed. Synthetic receipts are not that proof.

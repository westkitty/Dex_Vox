# Dex Vox plan reconciliation

This is a measured baseline against the 80-item Dex Vox Master Implementation and Release Directive and the original [twenty-upgrade checkpoint](../UPGRADES.md). It is not a claim that all 80 acceptance gates passed. The [tracked ledger](UPLIFT-LEDGER.md) is the item-by-item implementation and evidence record. Older entries reporting 48/31/1 grouped some incomplete behaviors under “implemented” and did not distinguish disabled experiments.

## Baseline checked before new changes

- Audited exact `ba247919c25a43cd7b6331d1ba2de1ed319dd89c`. GitHub main, the clean MacBook checkout, the Big Mac serving checkout, the launcher build marker and the served browser asset agreed. Inventory found one installed Brave-based Dex Vox app and one matching persistent Dock entry. Hosted [regression 48277450033](https://github.com/westkitty/Dex_Vox/actions/runs/48277450033) passed.
- Independently reran 408 Python tests and five Chromium journeys: Start/Resume recovery, ordinary keyboard controls, session privacy, both explicitly reviewed translation directions, and vocabulary hints with review before generation. Browser audio inputs were isolated fixtures, not the owner's microphone. The source detector for the validated release returned no findings; this is not a new VoiceOver or native Brave visual acceptance run.
- On the live release, one explicit local **text-only, no-history** session returned a reply from the real paired engine, closed its token, and returned all release-occupancy counts to zero. No microphone or voice output. The complete probe took roughly 23 seconds including startup and cleanup. Do not interpret that single text measurement as first-token, first-audio or acoustic p50/p95.
- The live voice-readiness check ran without replacing, synthesizing or approving a voice. Installation-specific binding results are reported privately. Text still works without a bound voice.

## What the earlier count hid

| Area | Proven boundary | Not verified or not shipped |
|---|---|---|
| Spoken roundtable (E10) | Bounded manual text Director, plus isolated spoken scheduler tests | The audited baseline had no spoken browser route; continuous multi-party discussion and physical acceptance remain open |
| Translation (E19) | Two explicitly reviewed English/Spanish phrase journeys, exact language voice and explicit playback in fixture | Continuous call interpretation or Brave/Zoom overlay; real bidirectional voice/mic acceptance |
| Canon review (48) | Offline private literal check with Unicode normalization and clearing on exit | The audited baseline did not flag meaning or paraphrases; automated advisories must never approve canon |
| Automation (59) | Local permissioned MCP production operations in fixture | Working private ChatGPT connector and real browse/audition workflow; do not expose loopback as a public listener |
| Experimental audio (65, 66, 72, 74) | Local comparisons and isolated race/queue proofs | Not enabled: semantic turn ending, false-interruption classification, parallel live TTS and adaptive playback buffering |
| Mixed microphone (71) | Isolated-channel activity and evaluation of supplied labels | No installed qualifying detector or active mixed-mic speaker separation |
| Vocabulary (70) and physical gates | Exact vocabulary-selection and manual review path; limited native file-fed recognition evidence | Paired accuracy evidence for ordinary speech and critical names; physical headset, echo, latency and listening gates |

A metadata “ready” result is not voice likeness. A synthetic or file-fed browser test is not a physical microphone check. Follow [voice release checks](../VOICE-RELEASE.md) for actual headset and echo verification and the 30-minute performance gate. Leave features off rather than enable an unproven experiment for the sake of the tally.


## Improvements following that baseline

- The explicit private canon advisory adds possible-conflict/uncertain flags using the installed paired-host model. The literal checklist remains separate and offline. Neither path approves canon. Synthetic fixtures cover request boundaries, ordered findings, refused malformed replies and stale-result clearing; real-model quality remains an owner review item.
- The vocabulary evaluation script compares the same approved audio and exact installed recognition model with spelling hints off and on, including ordinary speech and unintended hint insertions. It reports aggregate measures only and does not choose a winning setting. See [ASR comparison](../ASR-COMPARISON.md).
- The manual spoken pilot now holds the shared foreground lane while an operator records a bounded cue, reviews what the recognizer heard, then renders and explicitly plays it in one of two distinct approved voices. Nothing auto-advances until exact playback acknowledgement; Interrupt invalidates the current cue. The cue can be read as written, or the selected character can draft a single response on explicit request with the paired local model; the response can be edited before a separate Render and Play. No conversation history is supplied to the draft or written by this path, and Dex Vox does not write the cue or playback clip to its scenes. The existing exact-voice rendering service retains its existing artifact policy. The synthetic browser fixture is not physical device acceptance.
- The one-way call-send pilot adds an explicit BlackHole 2ch route for a reviewed English-to-Spanish phrase. The preview and call send use separate outputs; the pilot does not open, configure or receive audio from the call app. Physical device routing and the reverse direction remain open. See the [call-send guide](ONE-WAY-CALL-TRANSLATION.md).
- The separate return pilot lets the operator arm and record one consented Spanish phrase from an explicitly named BlackHole 2ch input, then review and play English only on distinct named physical headphones. The single installed bus cannot send and receive simultaneously; actual meeting audio and participant consent are not proved by fixtures.

### Re-run the paired text-only proof

With the installed Dex Vox app open on the MacBook, from its verified checkout:

```sh
python3 -m scripts.voice_paired_text_smoke --build "$(git rev-parse HEAD)"
```

Only run this when it is appropriate to generate one neutral test reply on the
paired host. The check requires a single SSH listener on the app's loopback port
and the exact non-fixture release. It skips a busy host, verifies the
already-installed default model and private text-only mode, sends one neutral
message, then closes only its own session. Success is a reply through the tunnel
without audio, not a physical microphone or playback test. It prints no reply,
session token, audio, or model name. Failure does not change models or resend the
message.

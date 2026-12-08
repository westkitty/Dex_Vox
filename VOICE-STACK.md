# Voice stack decision
Status: source audit and recommendation. No repository merge, remote push, deletion, or install.

| Codebase inspected | Purpose | Keep / reuse |
|---|---|---|
| [Dex Vox](https://github.com/westkitty/Dex_Vox/tree/693c388cc4f87dbaa8b933e1eaba2bab4c59a43a) | Continuous conversation, microphone, turn management and playback. The private branch adds a voice shelf, scene takes, and offline Live Talk. | Own the live app. Keep the existing native Tiger client separately launchable until real hardware proves the new path. |
| [DexSpeak](https://github.com/westkitty/DexSpeak/tree/043b0e128dd4de6e9d1a677cb394d15bf8b42175) | SwiftUI text-to-speech and cloning studio, Python backend, job queue, local providers, exports. Its streaming route accepts text and outputs macOS system-voice segments, not microphone conversation. | Keep the native studio optional. Borrow queue/export interface ideas; do not inherit the old startup/packaging stack or duplicate the voice catalog. |
| [DEX Voice Monologue](https://github.com/westkitty/DEX_Voice_Monologue/tree/94da60e3f37c535d1e90d1448cc3e82dbe1fbfa8) | React/Express long-form monologue renderer; uses Gemini for speech, has a historic British Dexter voice brief, script preprocessing, speed adjustment and WAV/MP3. | Reference only: test cases for preserving spoken words through chunking, plus mastering options. No Gemini or British persona by default; don't copy provider-specific IDs or assets. |
| [DexDiffusion / Image_Gen](https://github.com/westkitty/Image_Gen/tree/a1a865ef9273823116fef3ab6a8037a9f634e4af) | Actual local Designer, saved voices, auditions and Drama. Previous “DexVoice” performance-direction work already went here. | Own the voice studio and authoritative profile library. Pass stable profile IDs/fingerprints into Dex Vox, not voice weights or reference recordings. |

## Consolidation boundary
One source of truth for approved voices, one app for conversation. Do not combine histories, outputs, launchers, or accounts to make it look unified. Production scenes and live replies require the exact approved voice. Paid/cloud providers must not become a fallback. Native Tiger stays separate while the hardware gate is open.

## Verification
DexSpeak Python source parsed and pure text chunking ran; no macOS app or speech model was launched. Monologue's real parser, text coverage and WAV wrapper ran using local fixtures and no provider request. Dex Vox unit, browser and mock-backend tests do not establish Big Mac latency or speaker echo. On real hardware, use one manually approved saved profile, start the correct character, verify the same voice actually speaks, interrupt it once, and confirm the mic stops on End before broadening the release.

### Versioned frames and test replay

Live Talk frames now include version, a per-conversation correlation ID,
generation (the existing turn), and sequence. This correlation ID is
not the session token used to authorize requests. Audio, drain,
transcript and error frames have separate validated payload shapes.

The existing immediate interrupt still advances generation and clears
the queue before accepting new work. The bounded replay fixture is only
available to explicitly constructed synthetic sessions. It records
frame types, generations and sample counts, never transcripts, WAV
bytes, error details or credentials. It is not an end-user recording
feature or a physical mic test.

The distinction between ordinary data and urgent system actions was
informed by [Pipecat's pinned frame processor](https://github.com/pipecat-ai/pipecat/blob/7bc89fb9875e1315ffaac3826168f52faedf749e/src/pipecat/processors/frame_processor.py)
(BSD-2-Clause). No upstream code or dependency was imported.

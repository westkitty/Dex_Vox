# Dex Vox uplift ledger

Reference baseline: `e4e08b9`, first live text-capable deployment.
Rows describe the target, not a claim that it is already complete. Fixture evidence does not certify the physical audio release.

Current source tally: **35 verified**, **42 implemented with acceptance still open**, **3 pending**. Verified means the evidence named in that row, not that the current Dock app contains the change.

| ID | Scope | Status | Code or current evidence |
|---|---|---|---|
| U01 | Living Chamber: state-driven SVG geometry | implemented | State-driven geometry in live.js and desk.css; full visual re-review pending. |
| U02 | Character-specific typography, geometry and accents | verified | All five built-in cast members have distinct chamber geometry and name accents. Chromium verifies narrow/desktop contrast, Migraine Mode, reduced motion, and no mic side effects. |
| U03 | Real microphone RMS meter, reuse existing calculation | implemented | live.js reuses existing RMS and updates the meter at most 10 Hz; physical clipping test pending. |
| U04 | Immersive conversation mode | implemented | Focus mode keeps mic status, Start, Interrupt and End; desktop/narrow fixture proves keyboard exit and immediate active/pending track release. Physical microphone remains unverified. |
| U05 | Sticky Interrupt/End transport | implemented | Sticky active transport in index.html and desk.css. |
| U06 | Compact workspace navigation | verified | Named workspaces with active marker in a 57 px desktop and 100 px narrow mast. Keyboard, reflow and automatic synthetic mic release on navigation verified. |
| U07 | Explicit conversation phases | implemented | Live status and SVG share one existing transport state. |
| U08 | Service connection/readiness indicator | implemented | Passive service readout in desk.js and /api/readiness. |
| U09 | Monotonic session clock | implemented | Live clock uses performance.now and is cleared on detach. |
| U10 | Searchable Voice Shelf | verified | Brave tests cover named inline choices, contextual Tiger suggestion, draft rejection, exact search, and unchecked listening approval. IDs and fingerprints are in technical details. |
| U11 | Improved reference/candidate A/B audition | implemented | Browser-local reference and audition comparison with matched gains and shared start position; full audition acceptance still open. |
| U12 | Sample-accurate recording timeline | verified | Exact sample tape and pause counts; browser seek from a line and WAV sample count tested. |
| U13 | Contextual settings | implemented | Independent audio, model, character and privacy controls; persistence and accessibility re-audit remain. |
| U14 | Keyboard command palette | verified | Keyboard navigation with central registry, native dialog, unavailable command gating, no mic action. |
| U15 | Persistent low-stimulation Migraine Mode | verified | tests/viewport_browser.cjs: persists on reload; separate reduced-motion CSS. |
| U16 | Responsive layout | verified | Chromium: four ordinary widths, 200% and 400% reflow equivalents, and doubled text at 390 px across workspaces. Long titles and cast options fit. Native Brave toolbar zoom and physical devices remain unverified. |
| U17 | Typography and spacing hierarchy | verified | Smaller mast, clearer diagnostics, unchanged Starsilk identity; Chromium normal widths, enlarged text and magnified reflow reviewed. |
| U18 | Useful empty states | verified | No-voice cold path and service self-check preserved; Chromium desktop/narrow confirms first script line, missing-take guidance and first voice form. No recording or binding from any empty state. |
| U19 | Structured actionable errors | implemented | Brave verifies a terminal model error preserves the failed message separately from newer typing without auto-resend. Full error catalog still open. |
| U20 | Accessibility | implemented | Keyboard-only desktop and 390px semantics, skip/workspace focus, New Scene Escape and success focus, and Voice Shelf roving focus/explicit selection. VoiceOver and full-surface review remain. |
| E01 | Voice integrity monitor/history | verified | Explicit named cast checks use the existing exact-binding verifier. Private transition-only history; browser and store fixtures cover ready, stale, unavailable, unassigned and unreviewed without approval changes. |
| E02 | Scripted conversation rehearsal runner | verified | Versioned local fixture CLI runs the actual session state machine for discard/correct, hold and no-history. No production profile, engine, microphone, or network access. |
| E03 | Voice quality laboratory | implemented | Check selected audio measures duration, sample peak/RMS, full-scale sample count and quiet sections from exact source WAV without changes. Browser and numerical fixtures pass; listening/likeness judgment remains human. |
| E04 | Stage latency profiler | implemented | Live diagnostics captures worker wait, ASR, first model delta, first synthesis, first chunk, browser poll/decode/schedule and output estimate. Hardware benchmark pending. |
| E05 | Adaptive silence detection | implemented | Experimental and opt-in, not default. Bounded synthetic traces and microphone fixture distinguish a 600 ms hesitation from turn end; physical latency and false-end rates remain unverified. |
| E06 | Explicit acoustic calibration | implemented | User-started local microphone level check; no requests or retained raw audio and immediate track release on cancel/leave. Real device calibration remains open. |
| E07 | Echo diagnostics | implemented | Read only actual track settings after an explicit check or during a call; On/Off/Unknown supported without sending identifiers or changing audio safeguards. Physical echo/loopback remains open. |
| E08 | Explicit conversation bookmarks | verified | Save only an explicitly named, delivered text or acknowledged voice exchange. Private character isolation, removal, no-history denial, and absence of automatic saving covered by Python and Chromium (fixture audio only). |
| E09 | Continuity editor | verified | Search, preview, bounded revisions and restore tested in private profile/Chromium fixtures. Explicit recap selection for new sessions, with active privacy shown from the server and locked until the session ends. No-history never recalls notes. |
| E10 | Multi-character roundtable | implemented | Manual text-only roundtable with isolated character sessions and stop/pause. Simultaneous microphone and approved audio routing are not implemented or certified. |
| E11 | Director Mode | verified | Manual text cue per named speaker, 2–9 turn limits, pause/resume without automatic retries, end/clear and stale-result rejection. Local browser and engine fixtures verify the Director control flow. |
| E12 | Script import | verified | JSON v1 preview is read-only; bounded validation, atomic commit and idempotent retry with rollback tests. |
| E13 | Scene recovery | verified | Interrupted job listing, explicit exact pinned retry, stable retry ID, active take/voice gates and fixture browser playback. |
| E14 | Performance presets | implemented | Standard preserves 100 output tokens; Quick 56 and More room 160 require a compatible installed local model. Exact payload and active lock tested with fixtures; no download, voice change or real latency claim. |
| E15 | Service readiness | implemented | Bounded isolated read-only service probes; ASR readiness is not a physical-audio assertion. |
| E16 | Resource-aware inference | implemented | Installed-model preload is bounded, one at a time, and disallowed during calls; exact selected context size. A local count-only operations check includes held/text sessions, model prep and rehearsals. Hardware contention benchmark pending. |
| E17 | Pronunciation rehearsal | implemented | Direct render with the exact approved and reviewed voice using saved pronunciation rules; leaves written text unchanged. Unit and narrow browser audio fixture pass; real saved-voice listening not verified. |
| E18 | Portable profiles | verified | Style-only default JSON, explicit instruction/pronunciation opt-in, exact preview and stale-safe one-target apply. Browser and private-data fixtures verify protection of existing binding/privacy/history. No imported binding is accepted. |
| E19 | Bidirectional translation conversation | pending | Explicit languages; verify ASR/translation/TTS support; disabled until proven |
| E20 | Versioned diagnostics | implemented | Build SHA and diagnostic schema in /api/health and live diagnostics. |
| 41 | Character response length, initiative, cadence policies | implemented | Validated per-character reply style; Standard unchanged and opt-in styles bound replies. Browser persistence and fixture policy enforcement pass; human likeness/cadence remains open. |
| 42 | Alternate replies | verified | One alternate to the latest text turn reuses the preceding context. Engine and Chromium fixtures confirm only the chosen reply carries forward or can be bookmarked. No-history view retains neither for future context; voice branching is not enabled. |
| 43 | Hold/resume conversation | verified | Chromium fixture proves immediate track stop, explicit reacquisition, focus and ending on hold. Unit tests preserve acknowledged context, reject new input while held, and refuse a changed voice on resume. Physical mic remains unverified. |
| 44 | Replay last reply | verified | Brave fixture verifies replay of identical acknowledged audio buffers, no new inference or ACK, local interruption, and disposal on End. Hardware not certified. |
| 45 | Editable recognition confirmation | verified | Chromium and unit fixtures prove opt-in transcript edits are confirmed before generation, discard sends nothing, and stale confirmations fail. Physical recognition quality unverified. |
| 46 | Character revision history | verified | Private, capped, previewed and stale-safe revisions; syntax/voice slot/current no-history unaffected. Browser confirms rollback changes instructions and pronunciation only. |
| 47 | Character comparison arena | verified | Same cue, exact installed local model and standardized response settings for independent private text turns. Browser and engine fixtures verify randomized A/B, choice-to-reveal attribution, and stale-pair rejection. Real character quality remains a listening/reading judgment. |
| 48 | Canon boundary checks | implemented | Optional local owner-only checklist flags required, avoided and review phrases without retaining text or claiming semantic fidelity. Unit and CLI fixtures pass; in-app and owner-canon acceptance remain open. |
| 49 | Situational character modes | implemented | One-conversation Reflect, Challenge and Practice guidance yields to owner instructions and privacy. Prompt and local browser fixtures confirm neutral default, mode reset and no voice substitution. Real response quality unverified. |
| 50 | Signature performance library | implemented | Recording Desk picks by name, plays an exact imported take, and requires a fresh listening confirmation before saving its private SHA/revision reference. Browser and local fixtures verify playback and save; real-recording acceptance remains open. |
| 51 | Multi-scene productions | verified | Ordered production groups preserve existing scenes and takes; browser create/reorder/reopen/delete and exact read-only group chapter export/resume pass using fixtures. |
| 52 | Nondestructive scene editing | verified | Chromium 390px and SQLite fixtures exercise reorder, script-only duplicate, revise, removal, one-step undo, stale revisions, render guards, and preserved takes. |
| 53 | Audio finishing | verified | Immutable originals, browser trim revision invalidation, exact WAV frame counts and independent finished timing verified by timeline browser suite. |
| 54 | Caption/timing export | verified | Revision-pinned JSON, SRT and WebVTT use the selected take boundaries; exact JSON samples, rounded captions, no word alignment. |
| 55 | Portable production packages | verified | Actual browser download of a 30 MB, 3:34, 12-take production restored by CLI into a separate store. All 17 audio members, checksums, captions, selection and privacy isolation verified with fixtures; maximum limit and physical device not certified. |
| 56 | Conversation-priority scheduler | implemented | Existing render can finish; queued renders wait during foreground activity and an explicitly canceled queued job is not revived. Studio-worker fixture passes; real contention timing remains open. |
| 57 | Recoverable local vault | verified | Owner-private SQLite backup and verified isolated restore rehearsal on the inference host; no restoration over live data. |
| 58 | Local capability adapters | implemented | Narrow injectable recognition, streamed replies and exact-voice rendering protocols. Fixture parity keeps existing backends, bounded Ollama, lazy recognition and voice approval; real model performance unavailable. |
| 59 | Automation API/MCP | implemented | Existing bearer-gated local MCP and production endpoints; comprehensive authorization and ChatGPT connector acceptance remain. |
| 60 | Self-diagnosing launcher | implemented | Dock launcher checks protocol and exact serving SHA before launch. |
| 61 | Typed voice event bus | verified | Chromium on actual synthetic audio validates version, monotonic cursor and sequence, stable non-token correlation ID, typed WAV/sample counts, correct turn, drain and exact playback acknowledgement. |
| 62 | Priority interruption channel | implemented | Server interrupt clears bounded queue and releases blocked producer without waiting for playback; network priority benchmark pending. |
| 63 | Bounded pipeline queues | verified | Browser acknowledgement/backpressure and deterministic saturated queue interruption regression. |
| 64 | Deterministic event replay | verified | Fixture-only capture and deterministic metadata replay prove stale generation rejection, duplicate ACK, close, and redaction. |
| 65 | Semantic end-of-turn detection | implemented | Offline synthetic comparison finds both preserved and cut-off pauses using partial text. Prototype not enabled; requires streaming ASR and physical timing evidence. |
| 66 | False-interruption classification | implemented | Offline sustained-speech prototype cut synthetic false trips from 3 to 1 but added 60 ms on clear interruptions and missed short speech. Not enabled; requires physical and echo/replay proof. |
| 67 | Explicit character handoff protocol | verified | Chromium waits out old poll, voice readiness, pending capture and text responses; selecting a different cast slot ends old audio, does not start capture, and retains exact voice approval. Physical equipment and any LiveKit migration remain separate. |
| 68 | Incremental speech recognition | pending | Pinned local MLX source and cancellation probe available; cancelled async task does not stop decoder compute. Offline process quiescence and exact-installed-model quality/latency proof still required. |
| 69 | Tentative/final live captions | implemented | Portable reducer and fixtures discard obsolete actor/turn partials and require explicit final confirmation. Not yet wired to live ASR or a caption surface. |
| 70 | Character ASR vocabulary | implemented | Explicit local MLX option borrows only the selected character’s written pronunciation terms, always requires speech review, and preserves ordinary defaults. Real names and accuracy benchmarking still pending. |
| 71 | Optional speaker diarization | pending | WhisperLiveKit; test accuracy/resource cost; explicit consent and opt-in |
| 72 | Concurrent ordered sentence synthesis | implemented | Isolated scheduler proves actual overlap, bounded lookahead, ordered audio, stale cancellation and earlier-sentence failure semantics. Not enabled; live backend serializes TTS and still needs approved-engine concurrency and playback proof. |
| 73 | Punctuation-aware segmentation | implemented | Stable phrase boundaries with abbreviations, versions, quotes and names; text bypasses the five-chunk speech cap. Fixture proof only; no timing claim. |
| 74 | Adaptive playback buffering | implemented | Deterministic lab models jitter, drain and stale cancellation: adaptive removed a 50 ms gap in one repeated-jitter trace but added 50 ms startup and broke the 2 s target in another. Live fixed scheduler still unchanged; hardware proof open. |
| 75 | Data-driven character registry | verified | Versioned checked-in public metadata preserves all five stable built-in identities and order. Rejects malformed metadata; exact approved voice binding remains separate. |
| 76 | Shared engine lifecycle | implemented | Manual preload reuses a still-resident exact local digest and context only with sufficient lease, no keepalive renewal. Fixture reduces two starts to one; real broker residency, ASR and TTS lifecycle acceptance remain open. |
| 77 | Service capability manifests | implemented | Versioned passive manifest and explicit ASR capability. |
| 78 | Client/server compatibility negotiation | implemented | Local client checks protocol + exact release; existing loopback/origin policy unchanged. |
| 79 | Spoken-script discrepancy detection | implemented | Pin selected takes per scene, compare exact WAVs sequentially, report differences for human listening, stop safely and refuse stale changes. Browser and HTTP fixture proof; accuracy on real performances unverified. |
| 80 | Chaptered production export | verified | Advanced local CLI chooses complete scenes by exact title/ID; individually verified ZIP chapters, exact ordered sample bounds, owner-only folder, checksum and safe resumability. Isolated synthetic content, no physical playback claim. |
